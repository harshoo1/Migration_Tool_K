"""Blended data sources and maps. Expected values are worked out by hand."""

import csv
import json
from pathlib import Path

import pytest

from migrator.pipeline import run

# Two Madrid rows, no target for Lisbon, a target for Oslo that no sale uses.
SALES = "City,Country,Kind,Date,Sales\nMadrid,Spain,a,2020-01-05,10\nMadrid,Spain,b,2020-01-20,5\nLisbon,Portugal,a,2020-02-01,7\nParis,France,a,2020-02-03,8\n"
PLAN = "Town,Day,Target\nMadrid,2020-01-01,4\nMadrid,2020-02-01,6\nParis,2020-02-01,9\nOslo,2020-01-01,99\n"
CITY, KIND, MONTH = "none:City:nk", "none:Kind:nk", "tmn:Date:ok"
S_SUM, P_SUM, P_AVG, GAP = "s].[sum:Sales:qk", "p].[sum:Target:qk", "p].[avg:Target:qk", "s].[usr:gap:qk"
LAT, LON = "[s].[Latitude (generated)]", "[s].[Longitude (generated)]"


def ref(x):
    return f"[{x}]" if "].[" in x else f"[s].[{x}]"


def sheet(name, rows, text=(), filters="", first="s", encodings="", shelves=None, mark="Automatic"):
    sources = "".join(f"<datasource name='{n}'/>" for n in (first, "ps".replace(first, "")))
    r, c = shelves or (" / ".join(ref(x) for x in rows), "")
    marks = "".join(f"<text column='{ref(t)}'/>" for t in text)
    return f"""<worksheet name='{name}'><table><view><datasources>{sources}</datasources>
<datasource-dependencies datasource='s'>
<column-instance column='[City]' derivation='None' name='[{CITY}]' type='nominal'/>
<column-instance column='[Country]' derivation='None' name='[none:Country:nk]' type='nominal'/>
<column-instance column='[Kind]' derivation='None' name='[{KIND}]' type='nominal'/>
<column-instance column='[Date]' derivation='Month-Trunc' name='[{MONTH}]' type='ordinal'/>
<column-instance column='[Date]' derivation='Year' name='[yr:Date:ok]' type='ordinal'/>
<column-instance column='[gap]' derivation='User' name='[usr:gap:qk]' type='quantitative'/>
<column-instance column='[Sales]' derivation='Sum' name='[sum:Sales:qk]' type='quantitative'/></datasource-dependencies>
<datasource-dependencies datasource='p'>
<column-instance column='[Town]' derivation='None' name='[none:Town:nk]' type='nominal'/>
<column-instance column='[Target]' derivation='Sum' name='[sum:Target:qk]' type='quantitative'/>
<column-instance column='[Target]' derivation='CountD' name='[ctd:Target:qk]' type='quantitative'/>
<column-instance column='[Target]' derivation='Avg' name='[avg:Target:qk]' type='quantitative'/></datasource-dependencies>
{filters}</view><panes><pane><mark class='{mark}'/><encodings>{marks}{encodings}</encodings></pane></panes>
<rows>{r}</rows><cols>{c}</cols></table></worksheet>"""


def only(field, value):
    return (f"<filter class='categorical' column='{ref(field)}'><groupfilter function='member' "
            f"level='[{field}]' member='&quot;{value}&quot;'/></filter>")


def lod(*fields):
    return "".join(f"<lod column='{ref(f)}'/>" for f in fields)


SHEETS = {
    "by city": sheet("by city", [CITY], [S_SUM, P_SUM]),
    "gap": sheet("gap", [CITY], [GAP]),
    "average": sheet("average", [CITY], [P_AVG]),
    "city and kind": sheet("city and kind", [CITY, KIND], [S_SUM, P_SUM]),
    "city and month": sheet("city and month", [CITY, MONTH], [S_SUM, P_SUM]),
    "only b": sheet("only b", [CITY], [S_SUM, P_SUM], only(KIND, "b")),
    "map": sheet("map", [], shelves=(LAT, LON), encodings=lod(CITY, "none:Country:nk") + f"<size column='[{S_SUM}]'/>"),
    "areas": sheet("areas", [], shelves=(LAT, LON), mark="Multipolygon",
                   encodings=lod("none:Country:nk") + f"<color column='[{S_SUM}]'/><geometry column='[s].[Geometry (generated)]'/>"),
    # Refused, because the result would be a guess:
    "no link shown": sheet("no link shown", [KIND], [S_SUM, P_SUM]),
    "other date level": sheet("other date level", [CITY, "yr:Date:ok"], [S_SUM, P_SUM]),
    "link only filtered": sheet("link only filtered", [MONTH], [S_SUM, P_SUM], only(CITY, "Madrid")),
    "distinct count": sheet("distinct count", [CITY], ["p].[ctd:Target:qk"]),
    "second category": sheet("second category", [CITY, "p].[none:Town:nk"], [S_SUM]),
    "map split": sheet("map split", [], shelves=(LAT, LON), encodings=lod(CITY, KIND) + f"<size column='[{S_SUM}]'/>"),
    "map no place": sheet("map no place", [], shelves=(LAT, LON), encodings=lod(KIND)),
    "two maps": sheet("two maps", [], shelves=(f"{LAT} + {LAT}", LON), encodings=lod(CITY)),
}
REFUSED = list(SHEETS)[8:]


def source(name, file, cols, extra):
    fields = "".join(f"<column name='{n}' datatype='{t}' ordinal='{i}'/>" for i, (n, t) in enumerate(cols))
    records = "".join(f"<metadata-record class='column'><remote-name>{n}</remote-name><local-name>[{n}]</local-name>"
                      f"<parent-name>[{file}]</parent-name><local-type>{t}</local-type></metadata-record>" for n, t in cols)
    return f"""<datasource name='{name}' caption='{name.upper()}'><connection class='federated'><named-connections><named-connection name='c'>
<connection class='textscan' directory='.' filename='{file}'/></named-connection></named-connections>
<relation connection='c' name='{file}' table='[{file.replace('.', '#')}]' type='table'><columns header='yes' locale='en_US' separator=','>{fields}</columns></relation>
<metadata-records>{records}</metadata-records></connection>{extra}</datasource>"""


def book(folder: Path, plan: str = PLAN) -> Path:
    (folder / "sales.csv").write_text(SALES)
    (folder / "plan.csv").write_text(plan)
    s = source("s", "sales.csv", [("City", "string"), ("Country", "string"), ("Kind", "string"), ("Date", "date"), ("Sales", "integer")],
               "<column name='[City]' datatype='string' role='dimension' semantic-role='[City].[Name]'/>"
               "<column name='[Country]' datatype='string' role='dimension' semantic-role='[Country].[ISO3166_2]'/>"
               "<column name='[gap]' caption='Gap' datatype='integer' role='measure'>"
               "<calculation class='tableau' formula='SUM([Sales])-SUM([p].[Target])'/></column>")
    p = source("p", "plan.csv", [("Town", "string"), ("Day", "date"), ("Target", "integer")], "")
    (folder / "w.twb").write_text(f"""<workbook version='18.1'><datasources>{s}{p}</datasources>
<datasource-relationships><datasource-relationship source='s' target='p'><column-mapping>
<map key='[s].[{CITY}]' value='[p].[none:Town:nk]'/><map key='[s].[{MONTH}]' value='[p].[tmn:Day:ok]'/>
</column-mapping></datasource-relationship></datasource-relationships>
<worksheets>{''.join(SHEETS.values())}</worksheets></workbook>""")
    return folder / "w.twb"


def convert(folder, **kw):
    r = run(str(book(folder, **kw)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}, r


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    return convert(tmp_path_factory.mktemp("blends"))


def numbers(done, name):
    return sorted(list(csv.reader(open(done[0] / "checks" / f"{name}.expected.csv", encoding="utf-8")))[1:])


def test_blend_keeps_rows_of_the_first_source_only(done):
    assert done[2]["file_problems"] == 0
    assert numbers(done, "by city") == [["Lisbon", "7", "\\N"], ["Madrid", "15", "10"], ["Paris", "8", "9"]]
    assert numbers(done, "average") == [["Lisbon", "\\N"], ["Madrid", "5.0"], ["Paris", "9.0"]]


def test_blend_formula_is_empty_without_a_match(done):
    assert numbers(done, "gap") == [["Lisbon", "\\N"], ["Madrid", "5"], ["Paris", "-1"]]


def test_blend_repeats_the_total_of_the_linked_value(done):
    assert ["Madrid", "a", "10", "10"] in numbers(done, "city and kind") and ["Madrid", "b", "5", "10"] in numbers(done, "city and kind")
    assert numbers(done, "only b") == [["Madrid", "5", "10"]]  # the filter does not reach the second source


def test_every_linked_field_on_the_sheet_is_used(done):
    assert [(r[0], r[1][:7], *r[2:]) for r in numbers(done, "city and month")] == [
        ("Lisbon", "2020-02", "7", "\\N"), ("Madrid", "2020-01", "15", "4"), ("Paris", "2020-02", "8", "9")]


def test_maps(done):
    out, sheets, _ = done
    assert sheets["map"]["type"] == sheets["areas"]["type"] == "azureMap"
    assert numbers(done, "map") == [["Lisbon, Portugal", "7"], ["Madrid, Spain", "15"], ["Paris, France", "8"]]
    model = json.loads(next(out.glob("*.SemanticModel/model.bim")).read_text())["model"]
    kinds = {c["name"]: c.get("dataCategory") for t in model["tables"] for c in t["columns"]}
    assert (kinds["City"], kinds["Country"], kinds["City, Country"], kinds["Kind"]) == ("City", "Country", "Place", None)
    shown = {}
    for f in out.glob("*.Report/**/visual.json"):
        v = json.loads(f.read_text())["visual"]
        if v["visualType"] == "azureMap" and "filledMap" in v.get("objects", {}):
            shown[tuple(v["query"]["queryState"])] = v["objects"]["filledMap"][0]["properties"]["show"]["expr"]["Literal"]["Value"]
    assert shown[("Category", "Size")] == "false" and shown[("Category", "Tooltips")] == "true"


@pytest.mark.parametrize("name", REFUSED)
def test_unclear_blends_and_maps_are_refused(done, name):
    assert done[1][name]["status"] == "manual"


def test_linked_values_that_differ_by_case_are_refused(tmp_path):
    sheets = convert(tmp_path, plan=PLAN + "madrid,2020-01-01,1\n")[1]
    assert sheets["by city"]["status"] == "manual" and sheets["map"]["status"] == "check"
