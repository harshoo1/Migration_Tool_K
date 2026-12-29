"""Check the output without Power BI.

1. Every report file is validated against Microsoft's own published schemas.
2. Every DAX formula is checked: known functions, balanced brackets, and every
   table, column and measure it names must exist in the model.

This proves the files are well formed. It does not prove the numbers; only
running them in Power BI does.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft7Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT7

SCHEMAS = Path(__file__).parent / "schemas"
SITE = "https://developer.microsoft.com/json-schemas/"

FUNCTIONS = set("""
ABS ACOS ALL ALLEXCEPT ASIN ATAN AVERAGE AVERAGEX BLANK CALCULATE CEILING COALESCE CONCATENATEX CONTAINSSTRINGEXACT
CONVERT COS COUNT COUNTA COUNTAX COUNTROWS COUNTX DATE DATEDIFF DATEVALUE DAY DEGREES DISTINCT DISTINCTCOUNT
DISTINCTCOUNTNOBLANK DIVIDE EARLIER EDATE EXACT EXP FALSE FILTER FIND FLOOR FORMAT HOUR IF IFERROR INT ISBLANK
GENERATESERIES KEEPFILTERS LEFT LEN LN LOG LOWER MAX MAXX MEDIAN MEDIANX MID MIN MINUTE MINX MOD MONTH NOT NOW PATHITEM
PERCENTILEX.INC PI POWER QUARTER RADIANS RANKX RELATED REPT RIGHT ROUND SEARCH SECOND SELECTCOLUMNS SELECTEDVALUE
SIGN SIN SQRT STDEV.P STDEV.S STDEVX.P STDEVX.S SUBSTITUTE SUM SUMX SWITCH TAN TIME TODAY TRIM TRUE TRUNC UNICHAR
UNICODE UPPER USERPRINCIPALNAME VALUE VALUES VAR.P VAR.S VARX.P VARX.S WEEKDAY WEEKNUM YEAR ALLSELECTED TREATAS ISEMPTY CALCULATETABLE UNION CROSSJOIN DISTINCT REMOVEFILTERS
ADDCOLUMNS SUMMARIZE TOPN DATEADD DATESYTD TOTALYTD INDEX OFFSET WINDOW ORDERBY PARTITIONBY AND OR
""".split())
KEYWORDS = {"VAR", "RETURN", "NOT", "IN", "DOUBLE", "STRING", "INTEGER", "ASC", "DESC", "YEAR", "QUARTER", "MONTH",
            "WEEK", "DAY", "HOUR", "MINUTE", "SECOND"}
TOKEN = re.compile(r"""
    (?P<str>"(?:[^"]|"")*")
  | (?P<ref>(?:'(?:[^']|'')+')?\[(?:[^\]]|\]\])+\])
  | (?P<table>'(?:[^']|'')+')
  | (?P<word>[A-Za-z_][A-Za-z_0-9.]*)
  | (?P<num>\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+)
  | (?P<op>\|\||&&|<=|>=|<>|==|[-+*/^=<>&(),{}])
  | (?P<space>\s+)
""", re.X)


def check_dax(dax: str, columns: set[str], measures: set[str], tables: set[str]) -> list[str]:
    """Problems found in one formula. Names are compared the way Power BI does."""
    problems, depth, pos, variables = [], [], 0, set()
    toks = []
    while pos < len(dax):
        m = TOKEN.match(dax, pos)
        if not m:
            return [f"unexpected character {dax[pos]!r}"]
        pos = m.end()
        if m.lastgroup != "space":
            toks.append((m.lastgroup, m.group()))
    local = {dax_name.lower() for kind, dax_name in toks if kind == "str"}
    if ("word", "GENERATESERIES") in toks:  # its one column is always called Value
        local.add('"value"')
        if "[value]" in measures:
            problems.append("[Value] could mean a measure or a row of GENERATESERIES")
    for i, (kind, value) in enumerate(toks):
        after = toks[i + 1][1] if i + 1 < len(toks) else ""
        if kind == "op":
            if value in "({":
                depth.append(value)
            elif value in ")}":
                if not depth or depth.pop() + value not in ("()", "{}"):
                    problems.append("brackets do not match")
                    break
        elif kind == "ref":
            if value.startswith("'"):
                if value.lower() not in columns:
                    problems.append(f"{value} does not exist")
            elif value.lower() not in measures and f'"{value[1:-1].lower()}"' not in local:
                problems.append(f"measure {value} does not exist")
        elif kind == "table" and value.lower() not in tables:
            problems.append(f"table {value} does not exist")
        elif kind == "word":
            if i and toks[i - 1][1].upper() == "VAR":
                variables.add(value.lower())
            elif after == "(" and value.upper() not in ("RETURN", "NOT", "IN"):
                if value.upper() not in FUNCTIONS:
                    problems.append(f"{value} is not a known DAX function")
            elif value.upper() not in KEYWORDS and value.lower() not in variables:
                problems.append(f"unknown name {value}")
    if depth:
        problems.append("brackets do not match")
    return problems


def model_names(bim: dict) -> tuple[set[str], set[str], set[str]]:
    from .to_dax import quote_column, quote_table
    columns, measures, tables = set(), set(), set()
    for t in bim["model"]["tables"]:
        q = quote_table(t["name"])
        tables.add(q.lower())
        columns |= {(q + quote_column(c["name"])).lower() for c in t["columns"]}
        measures |= {quote_column(m["name"]).lower() for m in t.get("measures", [])}
    return columns, measures, tables


def check_model(bim: dict) -> list[str]:
    names = model_names(bim)
    out, seen = [], set()
    from .to_dax import quote_column, quote_table
    for r in bim["model"].get("relationships", []):
        for end in ("from", "to"):
            ref = quote_table(r[end + "Table"]) + quote_column(r[end + "Column"])
            if ref.lower() not in names[0]:
                out.append(f"A relationship uses {ref}, which does not exist")
    for t in bim["model"]["tables"]:
        for item in t["columns"] + t.get("measures", []):
            label = f"{t['name']}[{item['name']}]"
            if label.lower() in seen:
                out.append(f"{label} is defined twice")
            seen.add(label.lower())
            if "expression" in item:
                e = item["expression"]
                out += [f"{label}: {p}" for p in check_dax("\n".join(e) if isinstance(e, list) else e, *names)]
        for part in t["partitions"]:
            if part["source"]["type"] == "calculated":
                out += [f"{t['name']}: {p}" for p in check_dax(part["source"]["expression"], *names)]
    return out


@lru_cache(None)
def registry() -> Registry:
    pairs = []
    for p in SCHEMAS.rglob("*.json"):
        r = Resource.from_contents(json.loads(p.read_text()), default_specification=DRAFT7)
        pairs.append((SITE + p.relative_to(SCHEMAS).as_posix(), r))
    return Registry().with_resources(pairs)


@lru_cache(None)
def validator(url: str) -> Draft7Validator:
    return Draft7Validator({"$ref": url}, registry=registry())


def check_file(name: str, body: dict) -> list[str]:
    url = body.get("$schema", "")
    if not (SCHEMAS / url.removeprefix(SITE)).is_file():
        return [f"{name}: no schema to check against"]
    return [f"{name}: {'/'.join(map(str, e.absolute_path))}: {e.message[:200]}"
            for e in validator(url).iter_errors(body)]


def check_report_fields(files: dict[str, dict], bim: dict) -> list[str]:
    """Every field a visual uses must exist in the model."""
    columns, measures, _ = model_names(bim)
    from .to_dax import quote_column, quote_table
    out = []

    def visit(name, node, aliases):
        if isinstance(node, dict):
            if "From" in node and isinstance(node["From"], list):
                aliases = {**aliases, **{f["Name"]: f["Entity"] for f in node["From"]}}
            for kind in ("Column", "Measure"):
                f = node.get(kind)
                if isinstance(f, dict) and "Property" in f:
                    src = f["Expression"]["SourceRef"]
                    table = src.get("Entity") or aliases.get(src.get("Source"))
                    ref = (quote_table(table) if kind == "Column" else "") + quote_column(f["Property"])
                    if ref.lower() not in (columns if kind == "Column" else measures):
                        out.append(f"{name}: {ref} does not exist in the model")
            for v in node.values():
                visit(name, v, aliases)
        elif isinstance(node, list):
            for v in node:
                visit(name, v, aliases)
    for name, body in files.items():
        visit(name, body, {})
    return out
