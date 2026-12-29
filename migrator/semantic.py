"""Build the Power BI semantic model (model.bim) from the workbook."""

from __future__ import annotations

import base64
import itertools
import json
import math
import re
import zlib
from dataclasses import dataclass, field

from . import formula as F
from .fields import Fields, typed_calc
from .model import Issue, TableCalc, Workbook
from .to_dax import ToDax, Unsupported, quote_column, quote_table, text

DAX_TYPES = {"string": "string", "integer": "int64", "real": "double", "boolean": "boolean",
             "date": "dateTime", "datetime": "dateTime"}
M_TYPES = {"string": "type text", "integer": "Int64.Type", "real": "type number",
           "boolean": "type logical", "date": "type date", "datetime": "type datetime"}
PLACES = {"Country": "Country", "State": "StateOrProvince", "County": "County", "City": "City", "ZipCode": "PostalCode",
          "Latitude": "Latitude", "Longitude": "Longitude"}  # Tableau's kinds of place and Power BI's
AXIS_LIMIT = 50  # choices of parameters that one category may depend on
EMBED_LIMIT = 4_000_000  # characters of packed data kept inside the model
DATE_PARTS = {"Year": "year", "Quarter": "quarter", "Month": "month", "Day": "day", "Week": "week",
              "Weekday": "weekday", "Hour": "hour", "Minute": "minute", "Second": "second"}
DATE_TRUNCS = {"Year-Trunc": "year", "Quarter-Trunc": "quarter", "Month-Trunc": "month",
               "Week-Trunc": "week", "Day-Trunc": "day"}


@dataclass
class Formula:
    """What happened to one calculated field, for the report."""

    source: str
    name: str
    tableau: str
    dax: str = ""
    status: str = "rule"  # rule, check, inline, claude, manual
    notes: list[str] = field(default_factory=list)


def becomes_measure(fields: Fields, ds: str, name: str) -> bool:
    try:
        return fields.is_agg(ds, name)
    except (F.FormulaError, RecursionError):
        return False


class Names:
    """Hands out unique Power BI names. Power BI ignores case; Tableau does not."""

    def __init__(self, wb: Workbook, fields: Fields):
        self.taken_tables: set[str] = set()
        self.taken: dict[str, set[str]] = {}
        self.taken_measures: set[str] = set()
        self.wb, self.fields = wb, fields
        self.tables = {(ds.id, i): self.new_table(ds.related[i].caption if i else ds.caption)
                       for ds in wb.datasources.values() for i in ds.table_ids}
        self.param_tables = {p.name: self.new_table(p.caption) for p in wb.parameters.values()}
        self.columns: dict[tuple[str, str], str] = {}
        self.measure_for = None  # set by Model
        for ds in wb.datasources.values():
            for c in ds.columns.values():
                if c.datatype == "table" or becomes_measure(fields, ds.id, c.name):
                    continue  # a row count, or named when the measure is made
                self.columns[(ds.id, c.name)] = self.new_column(self.table_of(ds.id, c.name), c.caption)
        self.param_values = {p.name: self.new_measure(self.param_tables[p.name], p.caption + " value")
                             for p in wb.parameters.values()}

    @staticmethod
    def unique(name: str, taken: set[str]) -> str:
        name = re.sub(r"[\x00-\x1f]", " ", name).strip() or "Unnamed"
        out, n = name, 2
        while out.lower() in taken:
            out, n = f"{name} ({n})", n + 1
        taken.add(out.lower())
        return out

    def new_table(self, name: str) -> str:
        return self.unique(name, self.taken_tables)

    def new_column(self, table: str, name: str) -> str:
        return self.unique(name, self.taken.setdefault(table, set()))

    def new_measure(self, table: str, name: str) -> str:
        both = self.taken_measures | self.taken.setdefault(table, set())
        out = self.unique(name, both)
        self.taken_measures.add(out.lower())
        return out

    def table(self, ds: str, home: str = "") -> str:
        return self.tables[(ds, home or self.wb.datasources[ds].table_ids[0])]

    def table_of(self, ds: str, name: str) -> str:
        """The table a field lives in. Measures that read several go in the first."""
        try:
            return self.table(ds, self.fields.home(ds, F.Ref(name)))
        except (F.FormulaError, RecursionError):
            return self.table(ds)

    def column(self, ds: str, name: str) -> str:
        return quote_table(self.table_of(ds, name)) + quote_column(self.columns[(ds, name)])

    def param_measure(self, name: str) -> str:
        return quote_column(self.param_values[name])


class Model:
    def __init__(self, wb: Workbook, tables: dict, helper=None, links: dict | None = None):
        """tables: (data source, related table) -> data.Table, or None when data is missing."""
        self.wb, self.tables, self.helper = wb, tables, helper
        self.fields = Fields(wb)
        self.links = self.fields.links = links or {}
        for ds in wb.datasources.values():
            sizes = {i: len(tables[(ds.id, i)].rows) for i in ds.table_ids if tables.get((ds.id, i)) is not None}
            if sizes:
                self.fields.base[ds.id] = max(sizes, key=sizes.get)
        self.names = Names(wb, self.fields)
        self.names.measure_for = self.measure_for
        self.names.key_column = self.key_column
        self.formulas: list[Formula] = []
        self.calculated: dict[str, list[dict]] = {}
        self.formats: dict[str, str | None] = {}  # Tableau's number format of each measure
        self.measures: dict[str, list[dict]] = {}
        self.axes: list[tuple[str, str, str, str]] = []  # tables of values to show: (table, column, kind, DAX)
        self.failed: dict[tuple[str, str], str] = {}
        self.by_key: dict = {("param", p.name): self.names.new_column(self.names.param_tables[p.name], p.caption)
                             for p in wb.parameters.values()}
        for p in wb.parameters.values():
            if p.by_name:
                for part in ("name", "order"):
                    self.by_key[(f"param {part}", p.name)] = self.names.new_column(self.names.param_tables[p.name], f"{p.caption} {part}")
        self.done: set[tuple[str, str]] = set()
        self.external: dict[str, object] = {}  # data files written next to the model

    # ---- formulas ---------------------------------------------------------------

    def convert_all(self) -> None:
        for ds in self.wb.datasources.values():
            if not self.missing(ds.id):
                held = {(home, n) for home in ds.table_ids for n, _ in self.tables[(ds.id, home)].columns}
                for c in ds.columns.values():
                    if not c.is_calc and c.datatype != "table" and (c.table, c.remote or c.name) not in held:
                        self.failed[(ds.id, c.name)] = "it is not in the data"
            for col in list(ds.columns.values()):
                if col.is_calc:
                    self.convert(ds.id, col)

    def convert(self, ds: str, col) -> None:
        if (ds, col.name) in self.done:
            return
        self.done.add((ds, col.name))
        shown = col.formula if col.formula is not None else f"group of [{col.group_source}]"
        rec = Formula(self.names.table_of(ds, col.name), col.caption, shown)
        self.formulas.append(rec)
        try:
            tree = self.fields.tree(ds, col.name)
            if self.fields.blends(ds, tree):
                rec.status = "inline"
                rec.notes.append("Reads another data source, so it is worked out on each sheet that shows it. It is not a field of its own.")
                self.failed[(ds, col.name)] = "it reads another data source"
                return
            if self.fields.on_sheet(ds, tree):
                if typed_calc(TableCalc("Typed", ""), tree) is None:
                    self.fields.typed_parts(ds, tree)  # raises when there is no rule
                rec.status = "inline"
                rec.notes.append("A table calculation, so it is worked out on each sheet that shows it. It is not a field of its own.")
                self.failed[(ds, col.name)] = "it is a table calculation"
                return
            if col.bin_param:
                rec.status = "check"
                rec.notes.append(fixed_bin(self.wb, col))
            for n in F.walk(tree):  # fields it uses come first, so a failure is known here
                if isinstance(n, F.Ref) and n.ds is None and self.fields.column(ds, n.name).is_calc:
                    self.convert(ds, self.fields.column(ds, n.name))
            bad = self.blocked(ds, tree)
            if bad:
                raise Unsupported(f"it uses [{bad}], which was not converted")
            agg = self.fields.is_agg(ds, col.name)
            if not agg and self.fields.sheet_lods(ds, tree):
                rec.dax = ToDax(self.fields, self.names, ds, inline=True).agg(F.Call("SUM", (tree,)))  # raises when there is no rule
                rec.status = "inline"
                rec.notes.append("Depends on the fields of the sheet, so it is worked out inside each measure that totals it. The DAX here is its sum.")
                return
            t = ToDax(self.fields, self.names, ds, inline=agg or self.fields.uses_param(ds, col.name))
            if agg:
                rec.dax = t.wrap(t.agg(tree))
                self.add_measure(ds, ("calc", ds, col.name), col.caption, rec.dax, col.fmt)
            else:
                rec.dax = t.wrap(t.row(tree))
                table = self.names.table(ds, self.fields.home(ds, tree))
                if self.fields.uses_param(ds, col.name):
                    rec.status = "inline"
                    rec.notes.append("Reads a parameter, so it is worked out inside each measure and filter that uses it.")
                else:
                    self.add_column(table, self.names.columns[(ds, col.name)], rec.dax, col.datatype, col.fmt, PLACES.get(col.geo))
            rec.notes += t.notes
            if t.notes and rec.status == "rule":
                rec.status = "check"
        except (Unsupported, F.FormulaError, RecursionError) as e:
            reason = "it refers to itself" if isinstance(e, RecursionError) else str(e)
            self.fallback(ds, col, rec, reason)

    def fallback(self, ds: str, col, rec: Formula, reason: str) -> None:
        """No rule fits: ask Claude Code if allowed, otherwise leave it visibly undone."""
        rec.notes.append(f"No rule: {reason}.")
        try:
            self.fields.home(ds, F.Ref(col.name))
            clear = True
        except (F.FormulaError, RecursionError):
            clear = len(self.wb.datasources[ds].table_ids) == 1
        answer = self.helper(self, ds, col, reason) if self.helper and clear else None
        if answer:
            rec.status, rec.dax = "claude", answer["dax"]
            rec.notes.append("Written by Claude Code and not proven. " + answer.get("why", ""))
            if answer["kind"] == "measure":
                self.add_measure(ds, ("calc", ds, col.name), col.caption, rec.dax, col.fmt)
            else:
                name = self.names.columns.setdefault(
                    (ds, col.name), "") or self.names.new_column(self.names.table_of(ds, col.name), col.caption)
                self.names.columns[(ds, col.name)] = name
                self.add_column(self.names.table_of(ds, col.name), name, rec.dax, col.datatype, col.fmt)
            return
        rec.status = "manual"
        self.failed[(ds, col.name)] = reason

    def blocked(self, ds: str, node) -> str | None:
        """Name the unconverted field a formula depends on, if there is one."""
        for n in F.walk(node):
            if isinstance(n, F.Ref) and not self.fields.is_param(n):
                if (ds, n.name) in self.failed:
                    return self.fields.column(ds, n.name).caption
                sub = self.fields.tree(ds, n.name)
                hit = self.blocked(ds, sub) if sub is not None else None
                if hit:
                    return hit
        return None

    # ---- adding things ------------------------------------------------------------

    def add_column(self, table: str, name: str, dax: str, kind: str, fmt: str | None = None, category: str | None = None) -> None:
        c = {"type": "calculated", "name": name, "dataType": DAX_TYPES.get(kind, "string"),
             "expression": lines(dax), "summarizeBy": "none"}
        if f := format_string(fmt, kind):
            c["formatString"] = f
        if category:
            c["dataCategory"] = category
        self.calculated.setdefault(table, []).append(c)

    def add_measure(self, ds: str, key, name: str, dax: str, fmt: str | None = None, table: str | None = None) -> str:
        table = table or (self.names.table_of(ds, key[2]) if key[0] == "calc" else self.names.table(ds))
        final = self.names.new_measure(table, name)
        m = {"name": final, "expression": lines(dax)}
        self.formats[final] = fmt
        if f := format_string(fmt, "real"):
            m["formatString"] = f
        self.measures.setdefault(table, []).append(m)
        self.by_key[key] = final
        return final

    def measure_for(self, ds: str, name: str) -> str:
        """Reference to the measure of an aggregate calculated field."""
        key = ("calc", ds, name)
        if key not in self.by_key:
            if (ds, name) in self.failed:
                raise Unsupported(f"it uses [{self.fields.column(ds, name).caption}], which was not converted")
            self.convert(ds, self.fields.column(ds, name))  # needed early by another formula
            if key not in self.by_key:
                raise Unsupported(f"it uses [{self.fields.column(ds, name).caption}], which was not converted")
        return quote_column(self.by_key[key])

    def key_column(self, ds: str, node) -> str:
        """Reference to a helper column holding a formula that a level-of-detail expression groups by."""
        table = self.names.table(ds, self.fields.home(ds, node))
        if isinstance(node, F.Call) and node.name in ("DATEPART", "DATETRUNC") and len(node.args) == 2 and isinstance(node.args[1], F.Ref):
            parts = DATE_PARTS if node.name == "DATEPART" else DATE_TRUNCS  # the column that sheets show for this part
            shown = next((d for d, p in parts.items() if F.Lit(p, "string") == node.args[0]), None)
            if shown:
                return quote_table(table) + quote_column(self.date_column(ds, node.args[1].name, shown))
        key = ("key", ds, node)
        if key not in self.by_key:
            t = ToDax(self.fields, self.names, ds)
            dax = t.row(node)
            self.by_key[key] = self.names.new_column(table, "Level of detail key")
            self.add_column(table, self.by_key[key], dax, self.fields.type(ds, node))
        return quote_table(table) + quote_column(self.by_key[key])

    def date_column(self, ds: str, name: str, derivation: str) -> str | None:
        """A helper column holding a date part such as the year."""
        key = ("part", ds, name, derivation)
        if key in self.by_key:
            return self.by_key[key]
        fn, part = ("DATEPART", DATE_PARTS.get(derivation)) if derivation in DATE_PARTS else (
            "DATETRUNC", DATE_TRUNCS.get(derivation))
        if part is None:
            return None
        t = ToDax(self.fields, self.names, ds)
        dax = t.row(F.Call(fn, (F.Lit(part, "string"), F.Ref(name))))
        caption = f"{self.fields.column(ds, name).caption} ({derivation.replace('-Trunc', '')})"
        table = self.names.table_of(ds, name)
        final = self.names.new_column(table, caption)
        self.add_column(table, final, dax, "integer" if fn == "DATEPART" else "date")
        self.by_key[key] = final
        return final

    def axis(self, ds: str, node, caption: str, kind: str) -> tuple[str, str]:
        """A table with every value a formula can give, for each choice of the parameters it reads. Returns (table, column).

        A column of the data cannot follow a parameter. The measures of the sheet match their rows with this table instead.
        """
        key = ("axis", ds, node)
        if key not in self.by_key:
            t = ToDax(self.fields, self.names, ds, inline=True)
            value = t.row(node)
            choices = [[(v, self.param_literal(self.wb.parameters[p], x)) for x in self.choices(self.wb.parameters[p])]
                       for p, v in t.params.items()]
            if math.prod(len(c) for c in choices) > AXIS_LIMIT:
                raise Unsupported(f"[{caption}] is a category and depends on a parameter with too many values")
            table = self.names.new_table(caption)
            column = self.names.new_column(table, caption)
            data = quote_table(self.names.table(ds, self.fields.home(ds, node)))
            parts = [f"({' '.join(f'VAR {v} = {x}' for v, x in pick)} RETURN SELECTCOLUMNS({data}, {text(column)}, {value}))"
                     for pick in itertools.product(*choices)]
            self.axes.append((table, column, kind, f"DISTINCT({parts[0] if len(parts) == 1 else 'UNION(' + ', '.join(parts) + ')'})"))
            self.by_key[key] = (table, column)
        return self.by_key[key]

    @staticmethod
    def choices(p) -> list[str]:
        """The values of a parameter that a reader can pick in Power BI."""
        if p.domain == "range" and p.range_min and p.range_max:
            lo, hi, step = float(p.range_min), float(p.range_max), float(p.range_step or 1)
            count = int((hi - lo) / step + 1e-9) + 1
            if count <= 10000:
                return [str(round(lo + i * step, 10)) for i in range(count)]
        return p.members if p.domain == "list" and p.members else [p.value]

    def single_column(self, table: str) -> str:
        """A column with one value, for charts that show only measures."""
        key = ("single", table)
        if key not in self.by_key:
            self.by_key[key] = self.names.new_column(table, "All")
            self.add_column(table, self.by_key[key], '"All"', "string")
        return self.by_key[key]

    def alias_column(self, ds: str, name: str) -> str:
        """A helper column showing Tableau's renamed values."""
        key = ("alias", ds, name)
        if key not in self.by_key:
            col = self.fields.column(ds, name)
            t = ToDax(self.fields, self.names, ds)
            arms = tuple((F.Bin("=", F.Ref(name), F.Lit(k, "string")), F.Lit(v, "string"))
                         for k, v in col.aliases.items())
            table = self.names.table_of(ds, name)
            final = self.names.new_column(table, col.caption + " (display)")
            self.add_column(table, final, t.row(F.If(arms, F.Ref(name))), "string")
            self.by_key[key] = final
        return self.by_key[key]

    def ordered_column(self, table: str, shown: str, ds: str, name: str, order: list[str]) -> str:
        """A copy of a text column that Power BI sorts by its place in an order set by hand. Values outside the order come last.

        A copy, because a column cannot be sorted by a column that is worked out from itself."""
        key = ("ordered", table, shown, tuple(order))
        if key not in self.by_key:
            stored = self.names.column(ds, name)
            arms = ", ".join(f"{text(v)}, {n + 1}" for n, v in enumerate(order))
            place = self.names.new_column(table, f"{shown} (place)")
            self.add_column(table, place, f"SWITCH({stored}, {arms}, {len(order) + 1})", "integer")
            self.calculated[table][-1]["isHidden"] = True
            self.by_key[key] = self.names.new_column(table, f"{shown} (in order)")
            self.add_column(table, self.by_key[key], quote_table(table) + quote_column(shown), "string")
            self.calculated[table][-1]["sortByColumn"] = place
        return self.by_key[key]

    def clears_fields(self, measures: list[str]) -> bool:
        """True if a measure, or one it uses, clears the filter of a single field. It would miss a copy of that field."""
        text_of = {m["name"]: "\n".join(m["expression"]) if isinstance(m["expression"], list) else m["expression"]
                   for ms in self.measures.values() for m in ms}
        todo, seen = list(measures), set()
        while todo:
            name = todo.pop()
            if name in seen or name not in text_of:
                continue
            seen.add(name)
            if "ALLSELECTED(" in text_of[name]:
                return True
            todo += [n.replace("]]", "]") for n in re.findall(r"\[((?:[^\]]|\]\])+)\]", text_of[name])]
        return False

    # ---- output ---------------------------------------------------------------------

    def missing(self, ds: str) -> bool:
        return any(self.tables.get((ds, i)) is None for i in self.wb.datasources[ds].table_ids)

    def data_columns(self, ds, home: str = "") -> list[tuple[str, str]]:
        """(Power BI name, kind) for each stored column, in data file order."""
        table = self.tables.get((ds.id, home))
        stored = [c for c in ds.columns.values() if not c.is_calc and c.datatype != "table" and c.table == home]
        by_remote = {(c.remote or c.name): c for c in stored}
        if table is None:
            return [(self.names.columns[(ds.id, c.name)], c.datatype) for c in stored]
        out = []
        for name, kind in table.columns:
            c = by_remote.get(name)
            out.append((self.names.columns[(ds.id, c.name)] if c else
                        self.names.new_column(self.names.table(ds.id, home), name), kind))
        return out

    def build(self) -> dict:
        tables, external = [], False
        self.stored = {}  # Power BI table -> what was written, for the totals check
        hidden = {(m.table, m.column) for ks in self.links.values() for k in ks for m in k.made}
        for ds, home in [(d, i) for d in self.wb.datasources.values() for i in d.table_ids]:
            table = self.names.table(ds.id, home)
            cols = self.data_columns(ds, home)
            data = self.tables.get((ds.id, home))
            rows = data.rows if data else []
            m = embedded(cols, rows)
            if len(m) > EMBED_LIMIT:
                external = True
                file = re.sub(r"[^\w-]+", "_", table) + ".csv"
                self.external[file] = (cols, rows)
                m = csv_source(cols, file)
            self.stored[table] = (cols, m)
            urls = {n for d, n in self.wb.url_columns if d == ds.id}
            url_names = {self.names.columns[(ds.id, n)] for n in urls if (ds.id, n) in self.names.columns}
            places = {self.names.columns[(ds.id, c.name)]: PLACES[c.geo] for c in ds.columns.values()
                      if c.geo in PLACES and (ds.id, c.name) in self.names.columns}
            columns = []
            for name, kind in cols:
                c = {"name": name, "dataType": DAX_TYPES.get(kind, "string"), "sourceColumn": name, "summarizeBy": "none"}
                if kind in ("date", "datetime"):
                    c["formatString"] = "Short Date" if kind == "date" else "General Date"
                if name in places:
                    c["dataCategory"] = places[name]
                if name in url_names:
                    c["dataCategory"] = "WebUrl"
                if (home, name) in hidden:
                    c["isHidden"] = True
                columns.append(c)
            tables.append(self.table(table, columns + self.calculated.get(table, []), m))
        for p in self.wb.parameters.values():
            tables.append(self.param_table(p))
        for name, column, kind, dax in self.axes:
            tables.append({"name": name, "columns": [{"type": "calculatedTableColumn", "name": column, "dataType": DAX_TYPES.get(kind, "string"),
                                                      "sourceColumn": f"[{column}]", "summarizeBy": "none"}],
                           "partitions": [{"name": name, "mode": "import", "source": {"type": "calculated", "expression": dax}}]})
        model = {"culture": "en-US", "defaultPowerBIDataSourceVersion": "powerBI_V3",
                 "sourceQueryCulture": "en-US", "tables": tables,
                 "annotations": [{"name": "__PBI_TimeIntelligenceEnabled", "value": "0"}]}
        relationships = [r for ds, ks in self.links.items() for k in ks for r in k.tmsl(self, ds)]
        if relationships:
            model["relationships"] = relationships
        if external:
            model["expressions"] = [{"name": "DataFolder", "kind": "m", "expression":
                                     '"C:\\\\data" meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]'}]
        return {"compatibilityLevel": 1600, "model": model}

    def table(self, name: str, columns: list[dict], m: str) -> dict:
        t = {"name": name, "columns": columns, "partitions": [
            {"name": name, "mode": "import", "source": {"type": "m", "expression": m.split("\n")}}]}
        if self.measures.get(name):
            t["measures"] = self.measures[name]
        return t

    def param_literal(self, p, value: str) -> str:
        t = ToDax(self.fields, self.names, "")
        return t.literal(F.parse(value) if p.datatype in ("date", "datetime") else F.Lit(cast(value, p.datatype), p.datatype))

    def param_filter(self, name: str, value: str) -> str:
        """Picks a parameter value the way its slicer does."""
        p, table = self.wb.parameters[name], self.names.param_tables[name]
        if p.by_name:
            return f"TREATAS({{{text(p.shown(value))}}}, {quote_table(table)}{quote_column(self.by_key[('param name', name)])})"
        return f"TREATAS({{{self.param_literal(p, value)}}}, {quote_table(table)}{quote_column(self.by_key[('param', name)])})"

    def param_table(self, p) -> dict:
        table = self.names.param_tables[p.name]
        kind = p.datatype
        values = [cast(v, kind) for v in self.choices(p)]
        name = self.by_key[("param", p.name)]
        lit = self.param_literal(p, p.value)
        self.measures.setdefault(table, []).insert(0, {
            "name": self.names.param_values[p.name],
            "expression": f"SELECTEDVALUE({quote_table(table)}{quote_column(name)}, {lit})"})
        rows = [[v.strip("#") if kind in ("date", "datetime") else v] for v in values]
        cols = [(name, kind)]
        if p.by_name:  # the list shows the names, in the order of Tableau's list
            cols += [(self.by_key[("param name", p.name)], "string"), (self.by_key[("param order", p.name)], "integer")]
            rows = [[*r, p.shown(v), n + 1] for n, (r, v) in enumerate(zip(rows, self.choices(p)))]
        columns = [{"name": n, "dataType": DAX_TYPES.get(k, "string"), "sourceColumn": n, "summarizeBy": "none"} for n, k in cols]
        if p.by_name:
            columns[0]["isHidden"] = columns[2]["isHidden"] = True
            columns[1]["sortByColumn"] = columns[2]["name"]
        return self.table(table, columns, embedded(cols, rows))


def fixed_bin(wb: Workbook, col) -> str:
    p = wb.parameters[col.bin_param]
    return f"The groups of [{col.caption}] are fixed at the saved size of {p.value}. Changing [{p.caption}] in Power BI does not change them."


def cast(v: str, kind: str):
    if kind == "integer":
        return int(float(v))
    if kind == "real":
        return float(v)
    if kind == "boolean":
        return v.lower() == "true"
    return v


def lines(dax: str):
    return dax.split("\n") if "\n" in dax else dax


def m_text(s: str) -> str:
    return '"' + s.replace("#(", "#(#)(").replace('"', '""') + '"'


def m_types(cols) -> str:
    return "{" + ", ".join(f"{{{m_text(n)}, {M_TYPES.get(k, 'type text')}}}" for n, k in cols) + "}"


def embedded(cols, rows) -> str:
    """Pack rows into the query itself, the way Power BI's Enter Data does.

    The report then opens anywhere, with no gateway or file path to set up.
    """
    def cell(v):
        return v if v is None or isinstance(v, str) else ("true" if v else "false") if isinstance(v, bool) else repr(v)
    raw = json.dumps([[cell(v) for v in r] for r in rows], ensure_ascii=False, separators=(",", ":")).encode()
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    packed = base64.b64encode(c.compress(raw) + c.flush()).decode()
    names = ", ".join(f"#{m_text(n)} = _t" for n, _ in cols)
    return (
        "let\n"
        f'    Source = Table.FromRows(Json.Document(Binary.Decompress(Binary.FromText("{packed}", BinaryEncoding.Base64), Compression.Deflate)), '
        f"let _t = ((type nullable text) meta [Serialized.Text = true]) in type table [{names}]),\n"
        f'    Typed = Table.TransformColumnTypes(Source, {m_types(cols)}, "en-US")\n'
        "in\n    Typed")


def csv_source(cols, file: str) -> str:
    return (
        "let\n"
        f'    Source = Csv.Document(File.Contents(DataFolder & "\\{file}"), [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),\n'
        "    Headers = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),\n"
        '    Nulls = Table.ReplaceValue(Headers, "\\N", null, Replacer.ReplaceValue, Table.ColumnNames(Headers)),\n'
        f'    Typed = Table.TransformColumnTypes(Nulls, {m_types(cols)}, "en-US")\n'
        "in\n    Typed")


def format_string(fmt: str | None, kind: str) -> str | None:
    if fmt and fmt[0] in "ncpCNP" and any(ch in fmt for ch in "0#"):
        body = fmt[1:]
        return body if not body[:4].isdigit() else None
    return None


def case_clashes(table, limit: int = 3) -> list[str]:
    """Values that differ only by case. Power BI would merge them."""
    out = []
    for i, (name, kind) in enumerate(table.columns):
        if kind != "string":
            continue
        seen: dict[str, str] = {}
        for r in table.rows:
            v = r[i]
            if v is not None and seen.setdefault(v.lower(), v) != v:
                out.append(f"{name}: '{seen[v.lower()]}' and '{v}'")
                if len(out) >= limit:
                    return out
                break
    return out


def data_issues(wb: Workbook, tables: dict) -> list[Issue]:
    out = []
    for ds in wb.datasources.values():
        for home in ds.table_ids:
            t = tables.get((ds.id, home))
            if t is not None:
                out += table_issues(ds.related[home].caption if home else ds.caption, t)
    return out


def table_issues(where: str, t) -> list[Issue]:
    out = []
    if t:
        for c in case_clashes(t):
            out.append(Issue("check", where, f"Power BI treats these values as the same text ({c})."))
        for s in t.skipped:
            out.append(Issue("manual", where, f"Column '{s}' has a type Power BI cannot hold (such as a map shape)."))
    return out
