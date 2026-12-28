"""Decide what each Tableau sheet becomes in Power BI.

Every sheet ends up in exactly one state:
  converted  the rules cover it
  check      converted, with a known difference written down
  manual     something that changes its numbers could not be converted
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import formula as F
from .model import Instance, TextRun, Worksheet
from .semantic import DATE_PARTS, DATE_TRUNCS, Model
from .to_dax import ToDax, Unsupported, quote_column, quote_table
from .to_sql import ToSql
from .workbook import FIELD, bare

AGGS = {"Sum": "SUM", "Avg": "AVG", "Min": "MIN", "Max": "MAX", "Count": "COUNT", "CountD": "COUNTD",
        "Median": "MEDIAN", "Attribute": "ATTR", "Stdev": "STDEV", "StdevP": "STDEVP", "Var": "VAR", "VarP": "VARP"}
AGG_WORDS = {"SUM": "Sum of", "AVG": "Average of", "MIN": "Minimum of", "MAX": "Maximum of", "COUNT": "Count of",
             "COUNTD": "Distinct count of", "MEDIAN": "Median of", "ATTR": "Value of"}


@dataclass
class Field:
    """A column or measure placed on a visual."""

    table: str
    name: str
    measure: bool
    label: str
    kind: str = "string"
    column: str = ""  # Tableau column it came from
    sql: str | None = None

    @property
    def ref(self) -> str:
        return quote_column(self.name) if self.measure else quote_table(self.table) + quote_column(self.name)


@dataclass
class VisualFilter:
    field: Field
    kind: str  # in, notin, range, true
    values: list = field(default_factory=list)
    low: str | None = None
    high: str | None = None


@dataclass
class Visual:
    sheet: str
    type: str
    roles: dict[str, list[Field]] = field(default_factory=dict)
    filters: list[VisualFilter] = field(default_factory=list)
    title: str | None = None  # fixed title
    title_measure: Field | None = None
    title_style: TextRun | None = None
    status: str = "converted"
    notes: list[str] = field(default_factory=list)
    looks: list[str] = field(default_factory=list)
    markers: bool = False
    hide_line: bool = False
    hide_category: bool = False
    ref_lines: list[dict] = field(default_factory=list)
    colors: dict[str, str] = field(default_factory=dict)
    gradient: Field | None = None
    gradient_reversed: bool = False
    sql: str | None = None
    sql_problem: str | None = None

    def manual(self, message: str) -> None:
        self.status = "manual"
        self.notes.append(message)

    def check(self, message: str) -> None:
        if self.status == "converted":
            self.status = "check"
        self.notes.append(message)

    def fields(self) -> list[Field]:
        out = []
        for fs in self.roles.values():
            for f in fs:
                if (f.measure, f.table, f.name) not in [(x.measure, x.table, x.name) for x in out]:
                    out.append(f)
        return out


class SheetConverter:
    def __init__(self, model: Model):
        self.m = model

    def convert(self, ws: Worksheet) -> Visual:
        v = Visual(ws.name, "tableEx")
        if len(ws.datasources) > 1:
            v.manual("This sheet blends several data sources.")
        used = [i.ds for i in ws.rows + ws.cols + [e for _, e in ws.encodings] if i.ds in self.m.wb.datasources]
        self.ds = used[0] if used else (ws.datasources[0] if ws.datasources else None)
        if self.ds is None:
            v.manual("This sheet has no data source.")
            return v
        if self.m.tables.get(self.ds) is None:
            v.manual("Its data could not be read, so the visual is empty.")
        self.v, self.ws, self.gates, self.where = v, ws, [], []
        self.filters()
        self.layout()
        self.title()
        self.expected()
        return v

    # ---- fields --------------------------------------------------------------

    def is_measure(self, i: Instance) -> bool:
        return i.derivation in AGGS or i.derivation == "User"

    def tree(self, i: Instance):
        if i.derivation in AGGS:
            return F.Call(AGGS[i.derivation], (F.Ref(i.column),))
        if i.derivation in DATE_PARTS:
            return F.Call("DATEPART", (F.Lit(DATE_PARTS[i.derivation], "string"), F.Ref(i.column)))
        if i.derivation in DATE_TRUNCS:
            return F.Call("DATETRUNC", (F.Lit(DATE_TRUNCS[i.derivation], "string"), F.Ref(i.column)))
        return F.Ref(i.column)

    def field(self, i: Instance) -> Field | None:
        """Turn a field on the sheet into a Power BI column or measure."""
        if i.special == "generated":
            self.v.manual("Maps are not converted yet.")
            return None
        if i.special or i.ds != self.ds:
            return None
        try:
            if i.table_calc:
                raise Unsupported("a quick table calculation (such as running total or percent of total)")
            col = self.m.fields.column(i.ds, i.column)
            bad = self.m.blocked(i.ds, F.Ref(i.column))
            if bad:
                raise Unsupported(f"[{bad}] could not be converted")
            if self.is_measure(i):
                return self.measure(i, col)
            if i.derivation != "None" and i.derivation not in DATE_PARTS and i.derivation not in DATE_TRUNCS:
                raise Unsupported(f"'{i.derivation}' of [{col.caption}]")
            if self.m.fields.uses_param(i.ds, i.column):
                raise Unsupported(f"[{col.caption}] reads a parameter and is used as a category")
            sql = self.sql(self.tree(i))
            table = self.m.names.table(i.ds)
            if i.derivation == "None":
                name = self.m.names.columns[(i.ds, i.column)]
                if col.aliases and col.datatype == "string":
                    name = self.m.alias_column(i.ds, i.column)
                    arms = tuple((F.Bin("=", F.Ref(i.column), F.Lit(k, "string")), F.Lit(a, "string"))
                                 for k, a in col.aliases.items())
                    sql = self.sql(F.If(arms, F.Ref(i.column)))
                return Field(table, name, False, col.caption, col.datatype, i.column, sql)
            name = self.m.date_column(i.ds, i.column, i.derivation)
            return Field(table, name, False, f"{i.derivation.replace('-Trunc', '')} of {col.caption}",
                         "integer" if i.derivation in DATE_PARTS else "date", i.column, sql)
        except (Unsupported, F.FormulaError) as e:
            self.v.manual(f"Not converted: {e}.")
            return None

    def sql(self, node) -> str | None:
        try:
            return ToSql(self.m.fields, self.ds).sql(node)
        except (Unsupported, F.FormulaError) as e:
            self.v.sql_problem = str(e)
            return None

    def measure(self, i: Instance, col) -> Field:
        node = self.tree(i)
        fn = AGGS.get(i.derivation)
        base = col.caption if fn is None else f"{AGG_WORDS.get(fn, fn)} {col.caption}"
        kind = self.m.fields.type(self.ds, node)
        return self.gated(node, base, col.caption, kind, col.fmt, i.column)

    def gated(self, node, name: str, label: str, kind: str, fmt=None, column: str = "") -> Field:
        """A measure that also applies the sheet's parameter-driven filters."""
        key = ("sheet", self.ds, node, tuple(self.gates))
        table = self.m.names.table(self.ds)
        if key not in self.m.by_key:
            t = ToDax(self.m.fields, self.m.names, self.ds)
            dax = t.agg(node)
            for g in self.gates:
                dax = f"CALCULATE({dax}, KEEPFILTERS(FILTER({quote_table(table)}, {t.truth(g, False)})))"
            for n in t.notes:
                self.v.check(n)
            taken = name.lower() in self.m.names.taken_measures
            self.m.add_measure(self.ds, key, name + (" (this sheet's filter)" if taken and self.gates else ""), t.wrap(dax), fmt)
        return Field(table, self.m.by_key[key], True, label, kind, column, self.sql(node))

    def cell_text(self, i: Instance) -> Field | None:
        """A category shown as text in a grid cell."""
        plain = self.field(i)
        if plain is None or plain.measure:
            return plain
        key = ("text", self.ds, plain.name, tuple(self.gates))
        if key not in self.m.by_key:
            t = ToDax(self.m.fields, self.m.names, self.ds)
            dax = f"CONCATENATEX(VALUES({plain.ref}), {plain.ref}, UNICHAR(10), {plain.ref})"
            for g in self.gates:
                dax = f"CALCULATE({dax}, KEEPFILTERS(FILTER({quote_table(plain.table)}, {t.truth(g, False)})))"
            self.m.add_measure(self.ds, key, plain.label + " (text)", t.wrap(dax))
        sql = f"string_agg(distinct cast({plain.sql} as text), '\n')" if plain.sql else None
        return Field(plain.table, self.m.by_key[key], True, plain.label, "string", i.column, sql)

    # ---- filters ---------------------------------------------------------------

    def filters(self) -> None:
        for f in self.ws.filters:
            i = f.field
            if i.special == "measure_names" or f.kind == "all":
                continue
            if i.ds != self.ds:
                if i.ds not in self.m.wb.datasources and i.column.startswith("Action"):
                    self.v.check("A dashboard action filters this sheet. Power BI cross-filtering replaces it.")
                else:
                    self.v.manual("A filter uses a field from another data source.")
                continue
            try:
                self.filter(f)
            except (Unsupported, F.FormulaError) as e:
                self.v.manual(f"A filter was not converted: {e}.")

    def filter(self, f) -> None:
        i = f.field
        col = self.m.fields.column(i.ds, i.column)
        if f.kind == "unsupported":
            raise Unsupported(f"{f.detail} on [{col.caption}]")
        if i.table_calc:
            raise Unsupported(f"a table calculation on [{col.caption}]")
        node = condition(self.tree(i), f, self.m.fields.type(i.ds, self.tree(i)))
        if self.is_measure(i):
            raise Unsupported(f"a filter on the total of [{col.caption}]")
        self.where.append(self.sql(node))
        if self.m.fields.uses_param(i.ds, i.column):
            self.gates.append(node)
            return
        target = self.field(Instance(i.ds, i.column, i.derivation, i.type))
        if target is None:
            raise Unsupported(f"the field [{col.caption}] was not converted")
        raw = self.m.names.columns[(i.ds, i.column)]
        if i.derivation == "None":
            target = Field(target.table, raw, False, target.label, col.datatype, i.column)
        self.v.filters.append(VisualFilter(target, f.kind, f.values, f.low, f.high))

    # ---- layout ------------------------------------------------------------------

    def measure_names(self) -> list[Instance]:
        """Measures behind Tableau's Measure Names / Measure Values."""
        out = []
        for f in self.ws.filters:
            if f.field.special == "measure_names" and f.kind == "in":
                for v in f.values:
                    m = FIELD.search(v or "")
                    if m:
                        out.append(self.lookup(m.group(1), bare("[" + m.group(2) + "]")))
        return [x for x in out if x]

    def lookup(self, ds: str, name: str) -> Instance | None:
        m = re.match(r"^([a-z]+):(.*):([a-z]+)$", name)
        if not m:
            return Instance(ds, name)
        short = {"sum": "Sum", "avg": "Avg", "min": "Min", "max": "Max", "cnt": "Count", "ctd": "CountD",
                 "med": "Median", "attr": "Attribute", "usr": "User", "none": "None"}.get(m.group(1))
        if short is None:
            self.v.manual(f"Measure '{name}' uses an aggregation that is not converted yet.")
            return None
        return Instance(ds, m.group(2), short)

    def layout(self) -> None:
        ws, v = self.ws, self.v
        shelf = [i for i in ws.rows + ws.cols]
        uses_values = any(i.special == "measure_values" for i in shelf + [e for _, e in ws.encodings])
        r_dim = [i for i in ws.rows if not i.special and not self.axis(i)]
        c_dim = [i for i in ws.cols if not i.special and not self.axis(i)]
        r_mea = [i for i in ws.rows if self.axis(i)]
        c_mea = [i for i in ws.cols if self.axis(i)]
        for i in shelf:
            if i.special == "generated":
                self.field(i)
        enc = {}
        for tag, i in ws.encodings:
            if not i.special:
                enc.setdefault(tag, []).append(i)
        values = self.measure_names() if uses_values else []
        if uses_values and not values:
            v.manual("The list of measures shown on this sheet could not be read.")
        on_axis = any(i.special == "measure_values" for i in shelf)
        if on_axis:
            (r_mea if any(i.special == "measure_values" for i in ws.rows) else c_mea).extend(values)
        marks = set(ws.marks)

        if not r_mea and not c_mea:
            self.text_table(r_dim, c_dim, enc, values)
        elif r_mea and c_mea:
            self.scatter(r_mea, c_mea, r_dim + c_dim, enc)
        else:
            self.chart(r_mea or c_mea, c_dim if r_mea else r_dim, r_dim if r_mea else c_dim, enc, bool(r_mea), marks)
        self.tooltips(enc)
        if v.type in ("tableEx", "pivotTable"):
            self.gate_rows()
        unusual = marks - {"Automatic", "Text", "Bar", "Line", "Area", "Circle", "Shape", "Square", "Pie"}
        if unusual:
            v.manual(f"The {', '.join(sorted(unusual))} mark has no matching visual yet.")

    def axis(self, i: Instance) -> bool:
        """True for a measure drawn as an axis, not one written as a label."""
        return not i.special and self.is_measure(i) and i.type == "quantitative"

    def add(self, role: str, *instances) -> None:
        have = self.v.roles.setdefault(role, [])
        for i in instances:
            f = i if isinstance(i, Field) else self.field(i)
            if f and (f.table, f.name) not in [(h.table, h.name) for h in have]:
                have.append(f)

    def text_table(self, rows, cols, enc, values) -> None:
        v = self.v
        text = enc.get("text", []) + values
        for i in enc.get("color", []):
            v.looks.append("Cell colours are not carried over.")
            if self.is_measure(i) and not text:
                text = [i]
        if cols and text:
            v.type = "pivotTable"
            self.add("Rows", *rows)
            self.add("Columns", *cols)
            self.add("Values", *[self.cell_text(i) for i in text if i])
            if not v.roles["Rows"]:
                v.roles.pop("Rows")
        else:
            v.type = "tableEx"
            self.add("Values", *rows, *cols, *text)

    def gate_rows(self) -> None:
        """Hide rows a parameter-driven filter removes when no measure does it."""
        fields = self.v.fields()
        if self.gates and any(not f.measure for f in fields):
            f = self.gated(F.Call("COUNT", (F.Lit(1, "integer"),)), "Row shown", "Row shown", "integer")
            self.v.filters.append(VisualFilter(f, "true"))

    def scatter(self, ys, xs, dims, enc) -> None:
        v = self.v
        v.type = "scatterChart"
        if len(ys) > 1 or len(xs) > 1:
            v.manual("Several axes on one sheet are not converted yet for scatter plots.")
        self.add("X", xs[0])
        self.add("Y", ys[0])
        detail = dims + enc.get("lod", []) + [i for i in enc.get("text", []) if not self.is_measure(i)]
        if detail:
            self.add("Category", *detail)
        for i in enc.get("color", []):
            if self.is_measure(i):
                self.add("Tooltips", i)
                v.gradient = self.field(i)
                v.gradient_reversed = (self.ws.gradient or {}).get("reverse") == "true"
                v.looks.append("The colour scale is close to Tableau's, not identical.")
            else:
                self.add("Series", i)
        for i in enc.get("size", []):
            if self.is_measure(i):
                self.add("Size", i)
        if any(self.is_measure(i) for i in enc.get("text", [])):
            self.add("Tooltips", *[i for i in enc["text"] if self.is_measure(i)])
            v.looks.append("The number written beside the dot is in the tooltip instead.")
        v.ref_lines = [r for r in self.ws.ref_lines if r.get("formula") == "constant"]
        if len(v.ref_lines) < len(self.ws.ref_lines):
            v.check("Reference lines worked out from data (such as an average) are not converted yet.")

    def chart(self, measures, dims, other, enc, vertical, marks) -> None:
        v = self.v
        color = [i for i in enc.get("color", []) if not self.is_measure(i)]
        series = color[:1]
        category = [i for i in dims if (i.column, i.derivation) not in {(c.column, c.derivation) for c in series}]
        nested = len(category) < len(dims)  # the colour is also an axis level: side by side bars
        dated = any(i.derivation in DATE_PARTS or i.derivation in DATE_TRUNCS or
                    self.m.fields.type(i.ds, F.Ref(i.column)) in ("date", "datetime") for i in category)
        mark = next(iter(marks - {"Automatic"}), "Automatic") if len(marks) == 1 else "Automatic"
        distinct = list(dict.fromkeys(measures))
        if len(distinct) > 1 and not any(i.special == "measure_values" for i in self.ws.rows + self.ws.cols):
            v.check("Tableau draws these measures on separate axes. They share one axis here.")
        if len(marks) > 1 and marks <= {"Automatic", "Line", "Circle", "Shape"} and len(distinct) == 1:
            v.markers = True  # a line with dots drawn over it
        elif len(marks) > 1:
            v.check("Tableau mixes chart types on this sheet. One type is used here.")
        if other:
            v.check("Tableau repeats this chart for each value of a field. Small multiples hold it here.")
        if mark == "Pie":
            v.type = "pieChart"
            self.add("Category", *(series or category))
            self.add("Y", *(enc.get("wedge-size") or distinct))
            return
        if mark == "Line" or (mark == "Automatic" and dated):
            v.type = "lineChart"
        elif mark == "Area":
            v.type = "stackedAreaChart"
        elif mark in ("Circle", "Shape", "Square"):
            v.type, v.markers, v.hide_line = "lineChart", True, True
        elif not series or nested:
            v.type = "clusteredColumnChart" if vertical else "clusteredBarChart"
        else:
            v.type = "columnChart" if vertical else "barChart"
        if category:
            self.add("Category", *category)
        elif self.v.status != "manual":
            # Only measures side by side. Power BI charts still need a category.
            v.roles["Category"] = [Field(self.m.names.table(self.ds), self.m.single_column(self.ds), False, "All", sql="'All'")]
            v.hide_category = True
        self.add("Y", *distinct)
        if series:
            self.add("Series", *series)
            shown = self.m.fields.column(series[0].ds, series[0].column).aliases
            v.colors = {shown.get(k, k): c for k, c in self.ws.colors.get(series[0].column, {}).items()}
        if other:
            self.add("Rows", *other)
        if self.ws.ref_lines:
            v.check("Reference lines on this chart are not converted yet.")

    def tooltips(self, enc) -> None:
        if self.v.type in ("tableEx", "pivotTable"):
            return
        self.add("Tooltips", *[i for i in enc.get("tooltip", []) if self.is_measure(i)])
        if not self.v.roles["Tooltips"]:
            self.v.roles.pop("Tooltips")

    # ---- title ---------------------------------------------------------------------

    def title(self) -> None:
        ws, v = self.ws, self.v
        if ws.title is None:
            v.title = ws.name
            return
        shown = [r for r in ws.title if r.field or r.text.strip(" .\n")]
        v.title_style = shown[0] if shown else None
        if not any(r.field for r in ws.title):
            v.title = tidy("".join(r.text for r in ws.title))
            return
        parts = []
        for r in ws.title:
            if r.field is None:
                parts.append(F.Lit(r.text, "string"))
                continue
            if r.field.special or r.field.ds != self.ds:
                v.check("Part of the title comes from a field that is not converted.")
                continue
            node = self.tree(r.field)
            if r.field.derivation == "None":
                node = F.Call("ATTR", (node,))
            parts.append(F.Call("IFNULL", (F.Call("STR", (node,)), F.Lit("", "string"))))
        try:
            node = parts[0]
            for p in parts[1:]:
                node = F.Bin("+", node, p)
            v.title_measure = self.gated(node, f"Title of {ws.name}", "Title", "string")
        except (Unsupported, F.FormulaError) as e:
            v.title = ws.name
            v.check(f"The title could not be converted: {e}.")
        if not v.fields() and v.title_measure:
            # The sheet is only a title: show that text in the body.
            v.type = "tableEx"
            v.title_measure.label = " "
            v.roles = {"Values": [v.title_measure]}
            v.title_measure, v.title = None, ""

    # ---- expected numbers --------------------------------------------------------------

    def expected(self) -> None:
        v = self.v
        fields = v.fields()
        if v.status == "manual" or not fields:
            v.sql_problem = v.sql_problem or "the sheet is not fully converted"
            return
        if any(f.sql is None for f in fields) or None in self.where:
            v.sql_problem = v.sql_problem or "part of it has no expected-value rule"
            return
        select = ", ".join(f"{f.sql} AS c{n}" for n, f in enumerate(fields))
        groups = [str(n + 1) for n, f in enumerate(fields) if not f.measure]
        where = f" WHERE {' AND '.join(self.where)}" if self.where else ""
        group = f" GROUP BY {', '.join(groups)} ORDER BY {', '.join(groups)}" if groups else ""
        v.sql = f"SELECT {select} FROM {{table}}{where}{group}"

    def check_query(self, v: Visual) -> str:
        """A DAX query that returns the same table from Power BI."""
        args = [f.ref for f in v.fields() if not f.measure]
        for f in v.filters:
            if f.kind == "true":
                continue  # added below as a column: rows where it is blank drop out
            t = ToDax(self.m.fields, self.m.names, self.ds)
            node = condition(F.Ref("x"), f, f.field.kind)
            args.append(f"FILTER(ALL({f.field.ref}), {self.column_test(t, node, f)})")
        args += [f'"{x.label.strip() or "Text"} {n}", {x.ref}' for n, x in enumerate(v.fields()) if x.measure]
        args += [f'"(row shown)", {f.field.ref}' for f in v.filters if f.kind == "true"]
        return "EVALUATE\nSUMMARIZECOLUMNS(\n    " + ",\n    ".join(args) + "\n)\n"

    def column_test(self, t: ToDax, node, f: VisualFilter) -> str:
        t.value_ref = f.field.ref
        t.ref = lambda n, agg: f.field.ref
        t.type = lambda n: f.field.kind if isinstance(n, F.Ref) else self.m.fields.type(self.ds, n)
        return t.truth(node, False)


def condition(node, f, kind: str):
    """A filter as a formula, so filters and calculations share one set of rules."""
    def lit(v):
        if v is None:
            return None
        if kind == "string":
            return F.Lit(v, "string")
        if kind == "boolean":
            return F.Lit(v.lower() == "true", "boolean")
        return F.parse(v)
    if f.kind == "range":
        parts = []
        if f.low is not None:
            parts.append(F.Bin(">=", node, lit(f.low)))
        if f.high is not None:
            parts.append(F.Bin("<=", node, lit(f.high)))
        if not parts:
            raise Unsupported("a range filter with no limits")
        return parts[0] if len(parts) == 1 else F.Bin("AND", *parts)
    null = F.Call("ISNULL", (node,))
    solid = tuple(lit(v) for v in f.values if v is not None)
    has_null = None in f.values
    if f.kind == "in":
        if not solid:
            return null
        test = F.In(node, solid)
        return F.Bin("OR", test, null) if has_null else test
    if not solid:
        return F.Un("NOT", null)
    test = F.Un("NOT", F.In(node, solid))
    return F.Bin("AND", test, F.Un("NOT", null)) if has_null else F.Bin("OR", test, null)


def tidy(s: str) -> str:
    out = [x.strip() for x in s.split("\n")]
    return "\n".join(x for x in out if x and x != ".")
