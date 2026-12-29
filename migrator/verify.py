"""Compare the converted report's numbers with Tableau's, on a real DAX engine.

    python -m migrator.verify prepare <result folder> <work folder>
    python -m migrator.verify compare <result folder> <work folder>

Between the two, something must load load.json into Analysis Services and save
the answer of every query in <work>/queries as <work>/answers/<same name>.xml.
The workflow in .github/workflows/check-numbers.yml does that on Windows.
"""

from __future__ import annotations

import csv
import json
import math
import re
import sys
from datetime import date
from pathlib import Path

from lxml import etree

DATABASE = "MigrationCheck"
XSD = "{http://www.w3.org/2001/XMLSchema}"
ROWSET = "{urn:schemas-microsoft-com:xml-analysis:rowset}"
FIELD = "{urn:schemas-microsoft-com:xml-sql}field"


def prepare(result: Path, work: Path) -> None:
    bim = json.loads(next(result.glob("*.SemanticModel/model.bim")).read_text(encoding="utf-8"))
    model = bim["model"]
    model.pop("defaultPowerBIDataSourceVersion", None)  # known to Power BI only
    (work / "queries").mkdir(parents=True, exist_ok=True)
    (work / "answers").mkdir(exist_ok=True)
    create = {"createOrReplace": {"object": {"database": DATABASE}, "database": {
        "name": DATABASE, "compatibilityLevel": bim["compatibilityLevel"], "model": model}}}
    refresh = {"refresh": {"type": "full", "objects": [{"database": DATABASE}]}}
    (work / "load.json").write_text(json.dumps(create), encoding="utf-8")
    (work / "refresh.json").write_text(json.dumps(refresh), encoding="utf-8")
    for s in index(result):
        text = (result / "checks" / f"{s['file']}.dax").read_text(encoding="utf-8")
        (work / "queries" / f"{s['id']}.dax").write_text(text, encoding="utf-8")
    totals = (result / "checks" / "_data_totals.dax").read_text(encoding="utf-8")
    for n, q in enumerate(x for x in re.split(r"(?m)^(?=EVALUATE$)", totals) if x.strip()):
        (work / "queries" / f"total{n}.dax").write_text(q, encoding="utf-8")


def index(result: Path) -> list[dict]:
    return json.loads((result / "checks" / "_index.json").read_text(encoding="utf-8"))


def read_answer(path: Path) -> list[list]:
    """Rows of an XMLA answer. Empty values are left out of the XML, so columns come from its schema."""
    xml = etree.parse(str(path), etree.XMLParser(huge_tree=True, resolve_entities=False)).getroot()
    faults = [e.get("Description") for e in xml.iter() if isinstance(e.tag, str) and e.tag.endswith("}Error")]
    if faults:
        raise ValueError(faults[0])
    row = next((c for c in xml.iter(f"{XSD}complexType") if c.get("name") == "row"), None)
    if row is None:
        raise ValueError("the engine gave no table")
    names = [e.get("name") for e in row.iter(f"{XSD}element") if e.get(FIELD)]
    out = []
    for r in xml.iter(f"{ROWSET}row"):
        cells = {etree.QName(c).localname: c.text or "" for c in r}
        out.append([cells.get(n) for n in names])
    return out


def same(a: str | None, b: str | None) -> bool:
    """a comes from Tableau's engine, b from Power BI's."""
    if a is None or b is None:
        return a is b
    if a == b or a.lower() == b.lower() in ("true", "false"):
        return True
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-9)
    except ValueError:
        pass
    day = re.compile(r"\d{4}-\d\d-\d\d([T ][\d:.]+)?$")
    if day.match(a) and day.match(b):
        def full(x):
            d, t = x[:10], x[11:].split(".")[0]
            return d, t or "00:00:00"
        return full(a) == full(b)
    return False


def order(row: list) -> list:
    """Sort key that puts equal values of both engines in the same place."""
    out = []
    for v in row:
        try:
            out.append((1, f"{float(v):+025.6f}"))
        except (TypeError, ValueError):
            out.append((0, "") if v is None else (2, v[:10] if re.match(r"\d{4}-\d\d-\d\d", v) else v))
    return out


def compare_sheet(sheet: dict, expected: list[list], answer: list[list]) -> dict:
    cols = sheet["columns"]
    dims = [i for i, c in enumerate(cols) if not c["measure"]]
    nums = [i for i, c in enumerate(cols) if c["measure"]]
    want = [[r[i] for i in dims + nums] for r in expected]
    got = answer
    width = len(cols) + sheet["row_shown"]
    if any(len(r) != width for r in got):
        raise ValueError(f"the answer has {len(got[0])} columns, {width} were expected")
    if sheet["row_shown"]:
        got = [r[:-1] for r in got if r[-1] is not None]
    # Joined text: nothing and empty text look the same on screen.
    for n, i in enumerate(nums, len(dims)):
        if cols[i].get("text_list"):
            for r in want + got:
                r[n] = r[n] or None
    # Power BI may leave out a row whose numbers are all empty. Those are counted, not hidden.
    there = [order(r[:len(dims)]) for r in got]
    empty = [r for r in want if nums and dims and all(v is None for v in r[len(dims):]) and order(r[:len(dims)]) not in there]
    want = [r for r in want if r not in empty]
    want.sort(key=order)
    got.sort(key=order)
    bad = [] if len(want) == len(got) else [f"{len(want)} rows in Tableau, {len(got)} in Power BI"]
    for w, g in zip(want, got):
        if not all(map(same, w, g)):
            bad.append(f"Tableau {w}, Power BI {g}")
    return {"sheet": sheet["sheet"], "case": sheet.get("case", ""), "rows": len(want), "matches": not bad, "empty_rows": len(empty), "differences": bad}


def compare(result: Path, work: Path) -> bool:
    lines = []
    for s in index(result):
        with open(result / "checks" / f"{s['file']}.expected.csv", newline="", encoding="utf-8") as f:
            expected = [[None if v == "\\N" else v for v in r] for r in csv.reader(f)][1:]
        try:
            if s.get("day") and s["day"] != str(date.today()):
                raise ValueError(f"its numbers follow today's date and were worked out on {s['day']}: convert again and compare on the same day")
            lines.append(compare_sheet(s, expected, read_answer(work / "answers" / f"{s['id']}.xml")))
        except (ValueError, OSError, etree.XMLSyntaxError) as e:
            lines.append({"sheet": s["sheet"], "case": s["case"], "rows": len(expected), "matches": False, "empty_rows": 0, "differences": [str(e)]})
    tables = []
    for n, t in enumerate(json.loads((result / "checks" / "_data_totals.json").read_text(encoding="utf-8"))):
        want = [str(t["rows"])] + [None if v is None else repr(v) for v in t["totals"].values()]
        try:
            got = read_answer(work / "answers" / f"total{n}.xml")[0]
            ok, why = len(got) == len(want) and all(map(same, want, got)), f"Tableau {want}, Power BI {got}"
        except (ValueError, OSError, IndexError, etree.XMLSyntaxError) as e:
            ok, why = False, str(e)
        tables.append({"table": t["table"], "matches": ok, "difference": "" if ok else why})
    report = json.loads((result / "migration_report.json").read_text(encoding="utf-8"))
    by_sheet: dict[str, list[dict]] = {}
    for x in lines:
        by_sheet.setdefault(x["sheet"], []).append(x)
    good, all_sheets = sum(all(x["matches"] for x in xs) for xs in by_sheet.values()), report["sheets"]
    out = [f"# Numbers check: {report['name']}", "",
           f"**{good} of {all_sheets} sheets match the numbers from Tableau's data engine.** {len(by_sheet)} sheets were compared, "
           f"in {len(lines)} comparisons, because sheets that read a parameter are tried with several of its values.", "",
           f"Tables loaded with the right rows and totals: {sum(t['matches'] for t in tables)} of {len(tables)}.", "",
           "The converted model ran on Microsoft Analysis Services. How the visuals look was not checked.", "",
           "| Sheet | Comparisons | Rows compared | Result |", "|---|---|---|---|"]
    for name, xs in by_sheet.items():
        wrong = [x for x in xs if not x["matches"]]
        x = {"empty_rows": sum(x["empty_rows"] for x in xs), "matches": not wrong,
             "differences": [f"{x['case'] or 'saved view'}: {d}" for x in wrong for d in x["differences"][:1]]}
        note = f" ({x['empty_rows']} rows with no numbers left out)" if x["empty_rows"] else ""
        why = "" if x["matches"] else ": " + "; ".join(x["differences"][:3])[:600].replace("|", "\\|").replace("\n", " ")
        out.append(f"| {name} | {len(xs)} | {sum(y['rows'] for y in xs)} | {'Match' if not wrong else f'Different in {len(wrong)}'}{note}{why} |")
    out += [f"| Table {t['table']} | | | Different: {t['difference'][:400]} |" for t in tables if not t["matches"]]
    (work / "NUMBERS_CHECK.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    (work / "numbers_check.json").write_text(json.dumps({"sheets": lines, "tables": tables}, indent=1, ensure_ascii=False), encoding="utf-8")
    print("\n".join(out))
    return good == len(by_sheet) > 0 and all(t["matches"] for t in tables)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    step, result, work = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    if step == "prepare":
        prepare(result, work)
    else:
        sys.exit(0 if compare(result, work) else 1)
