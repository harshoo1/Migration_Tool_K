"""Decide what each Tableau sheet becomes in Power BI.

Every sheet ends up in exactly one state:
  converted  the rules cover it
  check      converted, with a known difference written down
  manual     something that changes its numbers could not be converted
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from . import formula as F
from . import links
from .data import quote
from .fields import rank_style, typed_calc, typed_part
from .model import Instance, TableCalc, TextRun, Worksheet
from .semantic import DATE_PARTS, DATE_TRUNCS, Model, fixed_bin
from .to_dax import SUNDAY, ToDax, Unsupported, quote_column, quote_table, text
from .to_sql import ToSql
from .workbook import FIELD, ROWS_OF, bare

AGGS = {"Sum": "SUM", "Avg": "AVG", "Min": "MIN", "Max": "MAX", "Count": "COUNT", "CountD": "COUNTD",
        "Median": "MEDIAN", "Attribute": "ATTR", "Stdev": "STDEV", "StdevP": "STDEVP", "Var": "VAR", "VarP": "VARP"}
LEVELS = ["ZipCode", "City", "County", "State", "Country"]  # finest place first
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
    homes: frozenset = frozenset()  # related tables it reads
    text_list: bool = False  # several values joined as text, so nothing and empty text look the same
    calc: tuple | None = None  # (kind, fields it runs along, fields it restarts for)
    once: tuple | None = None  # for a total of level-of-detail results: SQL of (keys, value, total)
    place: str = ""  # the hidden column Power BI sorts this one by, if its order was set by hand
    step: tuple = ()  # for a table calculation inside another one: (the totals, SQL of each step, fields it runs along, fields it restarts for)

    @property
    def ref(self) -> str:
        return quote_column(self.name) if self.measure else quote_table(self.table) + quote_column(self.name)

    @property
    def every(self) -> str:
        """DAX for all values of the field on the visual. Power BI also groups by the hidden column, so it has to be cleared too."""
        return f"ALLSELECTED({self.ref}{', ' + quote_table(self.table) + quote_column(self.place) if self.place else ''})"


@dataclass
class VisualFilter:
    field: Field
    kind: str  # in, notin, range, true, total (a measure that is 1 where the total passes)
    values: list = field(default_factory=list)
    low: str | None = None
    high: str | None = None


@dataclass(frozen=True)
class OnAxis:
    """Keeps the rows that belong to the values shown, for a category that changes with a parameter."""

    node: object
    ref: str  # the column of the table made by Model.axis

    def dax(self, t: ToDax, table: str) -> str:
        shown = t.once_before(("axis", self.ref), lambda: f"VALUES({self.ref})")
        return f"FILTER({table}, {t.row(self.node)} IN {shown})"


@dataclass(frozen=True)
class TopSet:
    """The values a top filter keeps when their order changes with a parameter."""

    node: object  # the total they are ordered by
    ref: str
    size: object
    kept: tuple = ()  # conditions of the context filters, which come first
    smallest: bool = False

    def dax(self, t: ToDax) -> str:
        # ALL() clears every filter: Tableau picks the values before the sheet's other filters.
        table = self.ref[:self.ref.rindex("[")]
        kept = t.once_before(("kept", self.kept), lambda: f"FILTER(ALL({table}), {t.truth(F.all_of(self.kept), False)})") if self.kept else ""
        total = f"(VAR _one = {self.ref} RETURN CALCULATE({t.agg(self.node)}, ALL(), TREATAS({{_one}}, {self.ref}){', ' * bool(kept)}{kept}))"
        rows = f"FILTER(CALCULATETABLE(VALUES({self.ref}), ALL()), NOT ISBLANK({total}))"
        return f"TOPN({t.agg(self.size)}, {rows}, {total}, {'ASC' if self.smallest else 'DESC'})"


@dataclass
class RefLine:
    """A straight line across a chart, at a fixed number or at a total of the numbers shown."""

    upright: bool  # it crosses the horizontal axis
    value: object  # a number, or the Field of a measure
    label: str
    show: str = ""  # what is written beside it: Name, Value or ValueAndName
    total: str = ""  # how it is worked out from the marks
    of: Field | None = None
    sql: str | None = None


FAULT = "The tool has a fault and could not handle this sheet"
CELL_COLOURS = "Cell colours are not carried over."
BAR_COLOURS = "Colours that follow a number are not carried over."

# How Tableau totals the marks for a reference line: its DAX and its SQL.
LINES = {"average": ("AVERAGEX", "avg(cast({} as double precision))"), "min": ("MINX", "min({})"), "max": ("MAXX", "max({})"),
         "sum": ("SUMX", "sum({})"), "median": ("MEDIANX", "percentile_cont(0.5) within group (order by {})")}
LINE_PARTS = {"axis-column", "value-column", "formula", "scope", "value", "label", "label-type", "id", "z-order", "tooltip-type",
              "enable-instant-analytics", "probability"}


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
    labels: bool = False  # the numbers are written on the marks
    second_axis: bool = False  # the line of a combined chart has a scale of its own
    hide_line: bool = False
    hide_category: bool = False
    ref_lines: list[RefLine] = field(default_factory=list)
    order: list[tuple[Field, str]] = field(default_factory=list)  # what the visual is sorted by, Ascending or Descending
    colors: dict[str, str] = field(default_factory=dict)
    gradient: Field | None = None
    gradient_reversed: bool = False
    paint: Field | None = None  # a measure for the colour of numbers or bars: a colour code, or a number if there is a scale
    painted: list[Field] = field(default_factory=list)  # the columns of a table it colours; empty for bars
    backs: bool = False  # it colours the cells and not the words in them
    scale: tuple = ()  # the colours for the smallest and the largest number
    colour_check: Visual | None = None  # the same sheet with the colour codes as a column, to compare them as well
    filled: bool = False  # a map that colours areas instead of drawing dots
    blends: list = field(default_factory=list)  # (data source, SQL) whose answers the expected numbers join
    must_hold: list = field(default_factory=list)  # (SQL that must be true in the data, what is wrong otherwise)
    sql: str | None = None
    sql_problem: str | None = None
    late: bool = False  # it needs FIXED formulas worked out after its context filters
    context_sql: str | None = None  # the same numbers with FIXED formulas worked out after the context filters

    def manual(self, message: str) -> None:
        self.status = "manual"
        if message not in self.notes:
            self.notes.append(message)

    def check(self, message: str) -> None:
        if self.status == "converted":
            self.status = "check"
        if message not in self.notes:
            self.notes.append(message)

    def fields(self) -> list[Field]:
        out = []
        for fs in self.roles.values():
            for f in fs:
                if (f.measure, f.table, f.name) not in [(x.measure, x.table, x.name) for x in out]:
                    out.append(f)
        return out


class SheetConverter:
    def __init__(self, model: Model, params: dict[str, str] | None = None):
        self.m, self.params = model, params or {}  # parameter values to use instead of the saved ones

    def convert(self, ws: Worksheet, late: bool = False) -> Visual:
        """One sheet. A fault of this tool on one sheet must not stop the others, so it is reported like any other gap."""
        try:
            return self.convert_sheet(ws, late)
        except Exception as e:  # not a known gap, which raises Unsupported and is handled where it happens
            v = Visual(ws.name, "tableEx")
            v.manual(f"{FAULT} ({type(e).__name__}: {str(e)[:100]}). Please tell the developers.")
            v.sql_problem = "the sheet is not fully converted"
            return v

    def convert_sheet(self, ws: Worksheet, late: bool = False) -> Visual:
        """late: work FIXED formulas out after the context filters, inside the measures of this sheet."""
        v = Visual(ws.name, "tableEx")
        used = [i.ds for i in ws.rows + ws.cols + [e for _, e in ws.encodings] if i.ds in self.m.wb.datasources]
        # In a blend, the first source listed is the primary one: it decides which rows show.
        self.ds = ws.datasources[0] if len(ws.datasources) > 1 else used[0] if used else (ws.datasources[0] if ws.datasources else None)
        if self.ds is None:
            v.manual("This sheet has no data source.")
            return v
        if self.m.missing(self.ds):
            v.manual("Its data could not be read, so the visual is empty.")
        source = self.m.wb.datasources[self.ds]
        if source.problem:
            v.manual(f"Its numbers would be wrong: {source.problem}.")
        self.many = len(source.table_ids) > 1
        self.filter_homes = []
        self.context = []  # the context filters: (their table, their SQL)
        self.late: tuple = ()  # the same as formulas, if FIXED formulas are worked out after them
        self.late_sql = {}
        self.v, self.ws, self.gates, self.where = v, ws, [], []
        self.unclear: list = []  # (date field, dates after the day of a relative date filter, its name, its place in where)
        self.onces: list[list[str]] = []  # see ToSql.onces
        self.lods: list[tuple] = []  # see ToSql.lods
        self.joins: list[tuple[tuple, str]] = []  # blended numbers already used, and how they join
        self.totals, self.calc_home, self.calc_tables, self.calc_measured = [], "", [], set()
        self.calc_filters: list = []  # filters on table calculations, as the workbook has them
        self.keeps: list[Field] = []  # measures that are 1 where a total passes its filter
        self.calc_keeps: list[tuple[Field, object]] = []  # filtered table calculations, and the filter of each
        if late:
            self.read_context()
        self.read_axes()
        self.filters()
        self.make_total_filters()
        self.layout()
        self.title()
        self.hide_rows()
        if not v.fields() and v.status != "manual":
            v.manual("Nothing on this sheet could be shown in Power BI.")
        self.calcs_fit()
        self.across_tables()
        if self.joins and self.gates:
            v.manual("It blends data sources and is filtered by a parameter.")
        self.lines()
        self.sort()
        self.expected()
        for x in v.ref_lines:  # each line is compared as well, as a number of its own
            if x.total and v.sql:
                x.sql = f"SELECT {x.sql.format(f'c{v.fields().index(x.of)}')} FROM ({v.sql}) AS marks"
        self.after_context()
        self.colour()
        return v

    def colour(self) -> None:
        """Colour numbers and bars by a measure. This is the last step and only about looks, so it never refuses a sheet."""
        v, ws = self.v, self.ws
        by = list(dict.fromkeys(i for t, i in ws.encodings if t == "color"))
        table = v.type in ("tableEx", "pivotTable")
        if v.status == "manual" or len(by) != 1 or by[0].special or not self.is_measure(by[0]):
            return
        numbers = [f for f in v.fields() if f.measure]
        if table:
            words = any(t == "text" for t, _ in ws.encodings) or any(i.special == "measure_values" for _, i in ws.encodings)
            v.backs = set(ws.marks) == {"Square"} or not words and set(ws.marks) <= {"Automatic", "Text"}
            if any(self.is_measure(i) for i in ws.rows + ws.cols if not i.special) or not (v.backs or words and not ws.own_colors and set(ws.marks) <= {"Automatic", "Text"}):
                return
            heads = {(i.column, i.derivation) for i in ws.rows + ws.cols}
            painted = [f for f in v.roles["Values"] if f.measure or v.type == "pivotTable"] if heads else v.roles["Values"]
        elif v.type in ("clusteredBarChart", "clusteredColumnChart", "barChart", "columnChart"):
            painted = []
            if len(v.roles.get("Y", [])) != 1 or v.roles.get("Series") or not set(ws.marks) <= {"Automatic", "Bar"}:
                return
        else:
            return
        before = v.status, list(v.notes), list(v.must_hold), v.sql_problem
        f = self.field(by[0])
        if v.status != before[0] or v.must_hold != before[2]:  # its colour is not worth a condition on the data
            f = None
        v.status, v.notes, v.must_hold, v.sql_problem = before
        dims = {x.ref for x in v.fields() if not x.measure}
        if f is None or not f.measure or not numbers or f.calc and set(f.calc[1]) | set(f.calc[2]) != dims:
            return
        value = self.colour_dax(by[0], f)
        if value is None:
            return
        # Power BI asks for the colour together with the numbers. It must stay empty where they are, or it would add rows.
        dax = f"IF(NOT ({' && '.join(f'ISBLANK({x.ref})' for x in numbers)}), {value[0]})"
        key = ("colour", self.ds, dax)
        if key not in self.m.by_key:
            self.m.add_measure(self.ds, key, f"Colour by {f.label}", dax, None, f.table)
        v.paint, v.painted, v.scale = Field(f.table, self.m.by_key[key], True, f.label), painted, value[1]
        v.looks = [x for x in v.looks if x not in (CELL_COLOURS, BAR_COLOURS)]
        if v.sql and value[2] and not any(x.calc or x.once or not x.sql or '"__' in x.sql for x in [*numbers, f]):
            sql = f"CASE WHEN {' OR '.join(f'{x.sql} IS NOT NULL' for x in numbers)} THEN {value[2]} END"
            self.v = replace(v, roles={**v.roles, "Colour": [replace(v.paint, sql=sql)]}, ref_lines=[], sql=None, notes=[], must_hold=[], paint=None)
            self.expected()
            v.colour_check, self.v = self.v if self.v.sql else None, v

    def colour_dax(self, i: Instance, f: Field) -> tuple[str, tuple, str] | None:
        """DAX for the colour of a number, or for the number itself and the two ends of its scale. Last, the colour in SQL."""
        scale = next(((s, kind, colours) for x, s, kind, colours in self.ws.scales if x == i), None)
        if scale:
            settings, kind, colours = scale
            ends = tuple(colours[::-1] if settings.get("reverse") == "true" else colours)
            if len(ends) < 2 or f.kind not in ("integer", "real"):
                return None
            if set(settings) <= {"type", "num-steps", "center", "reverse"} and settings.get("num-steps") == "2" and "center" in settings:
                # Which colour a number exactly in the middle gets is not known, so it gets none.
                at = f"{float(settings['center'])!r}"
                return f'SWITCH(TRUE(), ISBLANK({f.ref}), BLANK(), {f.ref} < {at}, "{ends[0]}", {f.ref} > {at}, "{ends[-1]}")', (), \
                    f"CASE WHEN {f.sql} < {at} THEN '{ends[0]}' WHEN {f.sql} > {at} THEN '{ends[-1]}' END"
            if set(settings) <= {"type", "reverse"} and kind == "ordered-sequential":
                return f.ref, (ends[0], ends[-1]), ""
            return None
        known = {k: c for k, c in self.ws.colors.get(i.column, {}).items() if c}
        if f.kind == "boolean":
            arms = [(f"{f.ref} = {k.upper()}()", f"{f.sql} = {k}", c) for k, c in known.items() if k in ("true", "false")]
        elif f.kind == "string":
            arms = [(f"EXACT({f.ref}, {text(k)})", f"{f.sql} = '" + k.replace("'", "''") + "'", c) for k, c in known.items() if k and not k.startswith("%")]
        else:
            return None
        if not arms:
            return None
        return (f"SWITCH(TRUE(), ISBLANK({f.ref}), BLANK(), " + ", ".join(f'{a}, "{c}"' for a, _, c in arms) + ")", (),
                "CASE " + " ".join(f"WHEN {b} THEN '{c}'" for _, b, c in arms) + " END")

    def read_context(self) -> None:
        """The context filters, needed before any formula is written."""
        try:
            for f in self.ws.filters:
                if f.context and f.kind != "all" and not f.field.special:
                    if f.field.ds != self.ds or f.kind not in ("in", "notin", "range") or self.is_measure(f.field) or f.field.table_calc:
                        raise Unsupported("a FIXED formula after this kind of context filter")
                    node = self.tree(f.field)
                    self.late += (condition(node, f, self.m.fields.type(self.ds, node)),)
            for node in self.late:
                home, test = self.m.fields.home(self.ds, node) if self.many else "", self.sql(node)
                if test is None:
                    raise Unsupported("a FIXED formula after this kind of context filter")
                self.late_sql.setdefault(home, []).append(test.replace("{fixed:", "{table:"))
        except (Unsupported, F.FormulaError) as e:
            self.v.manual(f"Not converted: {e}.")

    def read_axes(self) -> None:
        """Categories that change with a parameter, needed before any measure is written."""
        self.axes: dict = {}  # formula -> OnAxis, or why it cannot be shown
        for i in self.ws.rows + self.ws.cols + [e for _, e in self.ws.encodings]:
            if i.special or i.ds != self.ds or i.table_calc or self.is_measure(i) or i.column not in self.m.wb.datasources[self.ds].columns:
                continue
            node = self.tree(i)
            if node in self.axes or not self.m.fields.uses_param(i.ds, i.column) or self.m.blocked(i.ds, node) or self.m.fields.free(i.ds, node):
                continue
            col = self.m.fields.column(i.ds, i.column)
            try:
                if col.aliases:
                    raise Unsupported(f"[{col.caption}] reads a parameter, is used as a category and has renamed values")
                if self.late and self.m.fields.holds_lod(self.ds, node):
                    raise Unsupported(f"[{col.caption}] is a category that depends on a FIXED formula after a context filter")
                words = {"None": ""}.get(i.derivation, f" ({i.derivation.replace('-Trunc', '')})")
                table, name = self.m.axis(self.ds, node, col.caption + words, self.m.fields.type(self.ds, node))
                self.axes[node] = OnAxis(node, quote_table(table) + quote_column(name))
                self.gates.append(self.axes[node])
                self.axes[node, "place"] = (table, name)
            except (Unsupported, F.FormulaError) as e:
                self.axes[node] = str(e)

    def passing(self, home: str, tests: list[str]) -> str:
        """SQL for the rows of a table that pass the context filters."""
        return f"(SELECT * FROM {{table:{home}}}{f' AS {quote(home)}' if self.many else ''} WHERE {' AND '.join(tests)})"

    def after(self, sql):
        """The SQL of a formula whose FIXED parts are worked out after the context filters."""
        if isinstance(sql, tuple):  # what once() gives
            return [self.after(k) for k in sql[0]], self.after(sql[1]), sql[2]
        for home, tests in self.late_sql.items() if sql else ():
            sql = sql.replace(f"{{fixed:{home}}}", self.passing(home, tests))
        return sql

    def dax(self) -> ToDax:
        return ToDax(self.m.fields, self.m.names, self.ds, inline=True, context=self.late)

    def state(self, *nodes) -> tuple:
        """What a measure depends on besides its formula: the filters of this sheet that it applies itself."""
        parts = [*nodes, *(g.node if isinstance(g, (TopSet, OnAxis)) else g for g in self.gates)]
        return (*self.gates, *(("after", c) for c in self.late if any(self.m.fields.holds_lod(self.ds, n) for n in parts)))

    # ---- fields --------------------------------------------------------------

    def is_measure(self, i: Instance) -> bool:
        return i.derivation in AGGS or i.derivation == "User"

    def has_one_value(self, i: Instance) -> bool:
        """A field with the same value on every row, such as a unit chosen by a parameter, splits nothing."""
        if i.ds == "Parameters":
            return True
        try:
            return self.m.fields.one_value(i.ds, F.Ref(i.column))
        except F.FormulaError:
            return False

    @staticmethod
    def tree(i: Instance):
        if i.derivation in AGGS:
            return F.Call(AGGS[i.derivation], (F.Ref(i.column),))
        if i.derivation in DATE_PARTS:
            return F.Call("DATEPART", (F.Lit(DATE_PARTS[i.derivation], "string"), F.Ref(i.column)))
        if i.derivation in DATE_TRUNCS:
            return F.Call("DATETRUNC", (F.Lit(DATE_TRUNCS[i.derivation], "string"), F.Ref(i.column)))
        return F.Ref(i.column)

    def field(self, i: Instance) -> Field | None:
        """Turn a field on the sheet into a Power BI column or measure."""
        if i.special:
            return None
        try:
            if i.ds == "Parameters" and i.column in self.m.wb.parameters:
                p = self.m.wb.parameters[i.column]
                node = self.param_shown(p)
                return self.gated(node, p.caption, p.caption, self.m.fields.type(self.ds, node), None, i.column)
            if i.ds != self.ds:
                return self.other_source(i)
            if i.table_calc:
                return self.quick_calc(i)
            col = self.m.fields.column(i.ds, i.column)
            if i.derivation == "User" and self.m.fields.blends(i.ds, F.Ref(i.column)):
                node = self.with_blends(F.Ref(i.column))
                return self.gated(node, col.caption, col.caption, self.m.fields.type(i.ds, node), col.fmt, i.column)
            bad = self.m.blocked(i.ds, F.Ref(i.column))
            if bad:
                raise Unsupported(f"[{bad}] could not be converted")
            if col.bin_param and fixed_bin(self.m.wb, col) not in self.v.notes:
                self.v.check(fixed_bin(self.m.wb, col))
            if self.is_measure(i):
                return self.measure(i, col)
            if self.m.fields.sheet_lods(i.ds, F.Ref(i.column)):
                raise Unsupported(f"[{col.caption}] is an INCLUDE or EXCLUDE formula and is used as a category")
            if i.derivation != "None" and i.derivation not in DATE_PARTS and i.derivation not in DATE_TRUNCS:
                raise Unsupported(f"'{i.derivation}' of [{col.caption}]")
            if self.m.fields.uses_param(i.ds, i.column):
                if self.v.type == "tableEx" and col.datatype != "boolean" and self.m.fields.free(i.ds, F.Ref(i.column)):
                    # One value for the whole sheet, so a measure shows it without changing the rows.
                    return self.gated(F.Call("MIN", (F.Ref(i.column),)), col.caption, col.caption, col.datatype, col.fmt, i.column)
                axis = self.axes.get(self.tree(i))
                if not isinstance(axis, OnAxis):
                    raise Unsupported(axis or f"[{col.caption}] reads a parameter and is used as a category")
                table, name = self.axes[self.tree(i), "place"]
                kind = col.datatype if i.derivation == "None" else "integer" if i.derivation in DATE_PARTS else "date"
                if i.derivation.startswith("Week") and i.derivation != "Weekday" and not self.m.wb.datasources[i.ds].week_start and SUNDAY not in self.v.notes:
                    self.v.check(SUNDAY)
                return Field(table, name, False, col.caption if i.derivation == "None" else f"{i.derivation.replace('-Trunc', '')} of {col.caption}",
                             kind, i.column, self.sql(self.tree(i)), self.homes(F.Ref(i.column)))
            sql = self.sql(self.tree(i))
            table = self.m.names.table_of(i.ds, i.column)
            homes = self.homes(F.Ref(i.column))
            if i.derivation == "None":
                name = self.m.names.columns[(i.ds, i.column)]
                if col.aliases and col.datatype == "string":
                    name = self.m.alias_column(i.ds, i.column)
                    arms = tuple((F.Bin("=", F.Ref(i.column), F.Lit(k, "string")), F.Lit(a, "string"))
                                 for k, a in col.aliases.items())
                    sql = self.sql(F.If(arms, F.Ref(i.column)))
                order = self.kept_order(i, col)
                name, place = self.m.ordered_column(table, name, i.ds, i.column, order) if order else (name, "")
                return Field(table, name, False, col.caption, col.datatype, i.column, sql, homes, place=place)
            name = self.m.date_column(i.ds, i.column, i.derivation)
            if i.derivation.startswith("Week") and i.derivation != "Weekday" and not self.m.wb.datasources[i.ds].week_start and SUNDAY not in self.v.notes:
                self.v.check(SUNDAY)
            return Field(table, name, False, f"{i.derivation.replace('-Trunc', '')} of {col.caption}",
                         "integer" if i.derivation in DATE_PARTS else "date", i.column, sql, homes)
        except (Unsupported, F.FormulaError) as e:
            self.v.manual(f"Not converted: {e}.")
            return None

    def kept_order(self, i: Instance, col) -> list[str] | None:
        """An order set by hand that the model can keep, if it is the only order of the field."""
        if col.datatype != "string" or [k for j, k, _ in self.ws.sorts if j.ds == i.ds and j.column == i.column] != ["manual-sort"]:
            return None
        used = [x for x in self.ws.rows + self.ws.cols + [e for _, e in self.ws.encodings] if x.ds == i.ds and not x.special]
        if any(self.m.fields.sheet_lods(i.ds, F.Ref(x.column)) for x in used):
            return None  # EXCLUDE clears the filter of the field itself, not of its copy
        return next((v for j, v in self.ws.orders if j and j.ds == i.ds and j.column == i.column and j.derivation == "None"), None)

    def homes(self, node) -> frozenset:
        if not self.many:
            return frozenset({""})
        used = self.m.fields.node_tables(self.ds, node)
        return used or frozenset({self.m.fields.home(self.ds, node)})

    def source(self, home: str) -> str:
        """The table to read in SQL, under the name formulas give it."""
        return f"{{table:{home}}} AS {quote(home)}" if self.many else "{table:}"

    def gate(self, dax: str, t: ToDax) -> str:
        """Apply the sheet's parameter-driven filters to a measure."""
        for g in self.gates:
            if isinstance(g, TopSet):
                dax = f"CALCULATE({dax}, KEEPFILTERS({g.dax(t)}))"
                continue
            if isinstance(g, OnAxis):
                dax = f"CALCULATE({dax}, KEEPFILTERS({g.dax(t, quote_table(self.m.names.table(self.ds, self.m.fields.home(self.ds, g.node))))}))"
                continue
            if g in self.late:  # a context filter: a FIXED formula inside it reads all rows
                dax = f"CALCULATE({dax}, KEEPFILTERS({t.passing(self.m.fields.home(self.ds, g))}))"
                continue
            table = self.m.names.table(self.ds, self.m.fields.home(self.ds, g))
            dax = f"CALCULATE({dax}, KEEPFILTERS(FILTER({quote_table(table)}, {t.truth(g, False)})))"
        return dax

    def once(self, node):
        try:
            return ToSql(self.m.fields, self.ds, self.params).once(node)
        except (Unsupported, F.FormulaError):
            return None

    def sql(self, node, onces: list | None = None, lods: list | None = None) -> str | None:
        try:
            return ToSql(self.m.fields, self.ds, self.params, onces, lods).sql(node)
        except (Unsupported, F.FormulaError) as e:
            self.v.sql_problem = str(e)
            return None

    @staticmethod
    def param_shown(p):
        """A parameter as Tableau writes it on a sheet: by its display name, if the value has one."""
        ref = F.Ref(p.name, "Parameters")
        if not p.labels:
            return ref

        def lit(v):
            return F.Lit(v, "string") if p.datatype == "string" else F.Lit(v.lower() == "true", "boolean") if p.datatype == "boolean" else F.parse(v)
        return F.If(tuple((F.Bin("=", ref, lit(v)), F.Lit(name, "string")) for v, name in p.labels.items()), F.Call("STR", (ref,)))

    def measure(self, i: Instance, col) -> Field:
        node = self.tree(i)
        fn = AGGS.get(i.derivation)
        base = col.caption if fn is None else f"{AGG_WORDS.get(fn, fn)} {col.caption}"
        kind = self.m.fields.type(self.ds, node)
        return self.gated(node, base, col.caption, kind, col.fmt, i.column)

    # ---- blended data sources ----------------------------------------------------

    def other_source(self, i: Instance) -> Field:
        """A number from a secondary data source."""
        if i.ds not in self.m.wb.datasources:
            raise Unsupported(f"[{i.column}] belongs to a data source that is not in the workbook")
        col = self.m.fields.column(i.ds, i.column)
        if i.table_calc or i.derivation not in AGGS:
            raise Unsupported(f"[{col.caption}] comes from the second data source of a blend and is not a plain total")
        source = self.m.wb.datasources[i.ds].caption
        node = self.blended(i.ds, AGGS[i.derivation], i.column)
        return self.gated(node, f"{AGG_WORDS[AGGS[i.derivation]]} {col.caption} from {source}", f"{col.caption} ({source})",
                          node.type, col.fmt, i.column)

    def with_blends(self, node):
        """Replace the totals a formula takes from other data sources by numbers worked out for this sheet."""
        if not self.m.fields.blends(self.ds, node):
            bad = self.m.blocked(self.ds, node)
            if bad:
                raise Unsupported(f"[{bad}] could not be converted")
            return node
        if isinstance(node, F.Ref) and node.ds in (None, self.ds):
            return self.with_blends(self.m.fields.tree(self.ds, node.name))
        if isinstance(node, F.Call) and F.is_aggregate(node) and isinstance(node.args[0], F.Ref) and len(node.args) == 1:
            if node.args[0].ds not in (None, self.ds):
                return self.blended(node.args[0].ds, node.name, node.args[0].name)
        if isinstance(node, F.Un):
            return replace(node, arg=self.with_blends(node.arg))
        if isinstance(node, F.Bin):
            return replace(node, left=self.with_blends(node.left), right=self.with_blends(node.right))
        if isinstance(node, F.Call) and not F.is_aggregate(node) and not F.is_table_calc(node):
            return replace(node, args=tuple(self.with_blends(a) for a in node.args))
        if isinstance(node, F.If):
            return F.If(tuple((self.with_blends(c), self.with_blends(x)) for c, x in node.branches),
                        None if node.other is None else self.with_blends(node.other))
        raise Unsupported("the formula mixes two data sources in a way that has no rule")

    def blended(self, ds: str, fn: str, name: str) -> F.Given:
        """A total of the secondary source, for the values of the linking fields in each row.

        Tableau totals each source by itself and then matches them on the
        linking fields that are on the sheet. TREATAS does the same.
        """
        source = self.m.wb.datasources.get(ds)
        if source is None:
            raise Unsupported("it reads a data source that is not in the workbook")
        if fn not in ("SUM", "AVG", "MIN", "MAX"):
            raise Unsupported(f"{fn} of a blended data source")
        if source.problem or self.m.missing(ds):
            raise Unsupported(f"the data of {source.caption} could not be read completely")
        if self.m.fields.sheet_lods(ds, F.Ref(name)):
            raise Unsupported("an INCLUDE or EXCLUDE formula of a blended data source")
        if len(source.table_ids) > 1:
            raise Unsupported("a blend whose second data source has related tables")
        col = self.m.fields.column(ds, name)
        if self.m.blocked(ds, F.Ref(name)) or self.m.fields.uses_param(ds, name) or self.m.fields.is_agg(ds, name):
            raise Unsupported(f"[{col.caption}] of a blended data source")
        node, links_ = F.Call(fn, (F.Ref(name),)), self.linked(ds)
        t, q = ToDax(self.m.fields, self.m.names, ds, inline=True), ToSql(self.m.fields, ds)
        same = ", ".join(f"TREATAS(VALUES({self.link_column(self.ds, a)}), {self.link_column(ds, b)})" for a, b in links_)
        dax, key = f"CALCULATE({t.agg(node)}, {same})", (ds, fn, name)
        home = ""
        if self.many:  # show it only where the primary source has rows, as Tableau does
            home = self.rows_home()
            dax = f"IF(ISEMPTY({quote_table(self.m.names.table(self.ds, home))}), BLANK(), {dax})"
        if key not in [k for k, _ in self.joins]:
            n = len(self.joins)
            keys = [q.sql(self.tree(Instance(ds, *b))) for _, b in links_]
            sql = (f"SELECT {', '.join(f'{k} AS b{n}_k{x}' for x, k in enumerate(keys))}, {q.sql(node)} AS b{n}_v "
                   f"FROM {{table:}} GROUP BY {', '.join(str(x + 1) for x in range(len(keys)))}")
            own = ToSql(self.m.fields, self.ds, self.params)
            self.v.blends.append((ds, sql))
            self.joins.append((key, [own.sql(self.tree(Instance(self.ds, *a))) for a, _ in links_]))
        n = [k for k, _ in self.joins].index(key)
        return F.Given(dax, f"max(b{n}_v)", self.m.fields.type(ds, node), home)

    def blend_joins(self, column=lambda sql: sql) -> str:
        """SQL that adds the blended totals. column() turns a linking field into the name it has there."""
        return "".join(f" LEFT JOIN {{blend:{n}}} ON " + " AND ".join(f"{column(k)} = b{n}_k{x}" for x, k in enumerate(keys))
                       for n, (_, keys) in enumerate(self.joins))

    def rows_home(self) -> str:
        """The related table that has a row for every combination of fields this sheet shows."""
        items = self.ws.rows + self.ws.cols + [e for _, e in self.ws.encodings]
        homes = {self.m.fields.home(self.ds, F.Ref(i.column)) for i in items
                 if not i.special and i.ds == self.ds and not self.is_measure(i)}
        ks = self.m.links.get(self.ds, [])
        for h in sorted(homes, key=lambda h: (-len(self.m.tables[(self.ds, h)].rows), h)):  # most detailed first
            if all(links.only_matches(ks, h, o) for o in homes):
                return h
        raise Unsupported("a blend that shows fields of related tables whose rows do not all match")

    def linked(self, ds: str) -> list[tuple[tuple[str, str], tuple[str, str]]]:
        """The linking fields that are on this sheet, as (field here, field in the other source)."""
        found = [pairs if a == self.ds else [(y, x) for x, y in pairs]
                 for a, b, pairs in self.m.wb.blends if {a, b} == {self.ds, ds}]
        if len(found) != 1:
            raise Unsupported("the workbook does not say which fields link the two data sources")
        pairs = dict(found[0])
        if len(pairs) != len(found[0]):
            raise Unsupported("one field links to several fields of the other data source")
        items = self.ws.rows + self.ws.cols + [e for _, e in self.ws.encodings]
        shown = list(dict.fromkeys((i.column, i.derivation) for i in items
                                   if not i.special and i.ds == self.ds and not self.is_measure(i)))
        names = {c for c, _ in pairs}
        filtered = [(f.field.column, f.field.derivation) for f in self.ws.filters
                    if f.kind != "all" and f.field.ds == self.ds and not f.field.special]
        for x in shown + filtered:
            if x[0] in names and (x not in pairs or x not in shown):
                raise Unsupported(f"[{self.m.fields.column(self.ds, x[0]).caption}] links the two data sources, but not in the form this sheet uses")
        out = [(x, pairs[x]) for x in shown if x in pairs]
        if not out:
            raise Unsupported("no field on the sheet links the two data sources")
        for a, b in out:
            self.links_safely(a, ds, b)
        return out

    def links_safely(self, a: tuple[str, str], ds: str, b: tuple[str, str]) -> None:
        """Refuse a link whose values Tableau and Power BI could match differently."""
        ca, cb = self.m.fields.column(self.ds, a[0]), self.m.fields.column(ds, b[0])
        if ca.is_calc or cb.is_calc or ca.aliases or cb.aliases:
            raise Unsupported(f"the data sources are linked by [{ca.caption}], which is a formula or shows other names")
        if "?" in (a[1], b[1]) or a[1] != b[1] or ca.datatype != cb.datatype:
            raise Unsupported(f"the data sources are linked by [{ca.caption}], but the two sides differ in type")
        values = []
        for source, col in ((self.ds, ca), (ds, cb)):
            t = self.m.tables[(source, col.table)]
            at = next((n for n, (name, _) in enumerate(t.columns) if name == (col.remote or col.name)), None)
            if at is None:
                raise Unsupported(f"[{col.caption}] is not in the data")
            values.append({None if r[at] == "" else r[at] for r in t.rows})
        if None in values[0] and None in values[1]:
            raise Unsupported(f"[{ca.caption}] links the two data sources and is empty in some rows of both")
        words = {x for x in values[0] | values[1] if isinstance(x, str)}
        if ca.datatype == "string" and len({x.lower().rstrip() for x in words}) != len(words):
            raise Unsupported(f"some values of [{ca.caption}] differ only by upper or lower case or by spaces at the end, which Power BI treats as equal")

    def link_column(self, ds: str, x: tuple[str, str]) -> str:
        name = self.m.names.columns[(ds, x[0])] if x[1] == "None" else self.m.date_column(ds, *x)
        return quote_table(self.m.names.table_of(ds, x[0])) + quote_column(name)

    # ---- table calculations ------------------------------------------------------

    def runs_along(self, c) -> tuple[list[Instance], list[Instance]]:
        """Split the sheet's fields into those a calculation runs along and those it restarts for."""
        def dims(items):
            return list(dict.fromkeys(i for i in items if not i.special and not self.is_measure(i)))
        rows, cols = dims(self.ws.rows), dims(self.ws.cols)
        marks = [i for i in dims(e for _, e in self.ws.encodings) if i not in rows + cols and not self.has_one_value(i)]
        if c.direction == "Field":
            every = rows + cols + marks
            named = set(c.along)  # by the name of the field on the sheet, or of the plain field
            along = [i for i in every if self.instance_name(i) in named or i.derivation == "None" and i.column in named]
            if len(along) != len(named) or any({self.instance_name(i), i.column} <= named for i in along):
                raise Unsupported("a table calculation along a field that is not on the sheet")
        elif marks and not rows + cols:
            every = along = marks
        else:
            every = rows + cols
            if marks:  # the parts of a stacked bar count along with the axis, see docs/DECISIONS.md. For other charts this is not known
                coloured = {e for t, e in self.ws.encodings if t == "color"}
                dated = any(self.m.fields.type(i.ds, F.Ref(i.column)) in ("date", "datetime") for i in every)
                if c.kind != "PctTotal" or not set(marks) <= coloured or not (set(self.ws.marks) == {"Bar"} or set(self.ws.marks) <= {"Bar", "Automatic"} and not dated):
                    raise Unsupported("a table calculation on a sheet that is also split by colour or detail")
                every, rows, cols = every + marks, rows + marks, cols + marks
            along = {"Rows": cols, "Columns": rows, "Table": every}.get(c.direction)
            if along is None:
                raise Unsupported("a table calculation that restarts in each pane or cell")
        if not along:
            raise Unsupported("a table calculation with no field to run along")
        return along, [i for i in every if i not in along]

    def instance_name(self, i: Instance) -> str | None:
        return self.ws.names.get(i)

    def quick_calc(self, i: Instance) -> Field:
        """Percent of total, running total, moving calculation, difference or rank."""
        c = i.calc
        if c is None:
            raise Unsupported("this kind of table calculation, or a setting on it")
        if c.kind == "Typed":
            single = typed_calc(c, self.m.fields.tree(i.ds, i.column))
            if single is None:
                return self.composed(i, c)
            c, node = single
            col = self.m.fields.column(i.ds, i.column)
            bad = self.m.blocked(i.ds, node)
            if bad or self.m.fields.blends(i.ds, node):
                raise Unsupported(f"[{col.caption}] uses a field that could not be converted")
            base = self.gated(node, f"Number behind {col.caption}", col.caption, self.m.fields.type(i.ds, node), None, i.column)
            adds, title = isinstance(node, F.Call) and node.name in ("SUM", "COUNT"), col.caption
        else:
            base = self.field(replace(i, table_calc=False, calc=None))
            adds, title = i.derivation in ("Sum", "Count"), None
        if base is None:
            raise Unsupported("its number could not be converted")
        along, rest = ([self.field(x) for x in xs] for xs in self.runs_along(c))
        if None in along + rest:
            raise Unsupported("a table calculation over a field that was not converted")
        self.one_home([base, *along, *rest])
        fmt, b = self.m.fields.column(self.ds, i.column).fmt, base.ref
        if c.kind == "PctTotal":
            clear = ", ".join(f.every for f in along)
            dax = f"DIVIDE({b}, CALCULATE({b}, {clear}))"
            name, fmt = f"Percent of total {base.label}", "p0.00%"
        elif c.kind == "Rank":
            dax, name, fmt = self.rank_dax(c, b, along), f"Rank of {base.label}", None
        else:
            d = along[0]
            self.one_order(along, rest)
            now, at = self.place_of(d)
            if c.kind in ("CumTotal", "CumPct"):
                if not adds:
                    raise Unsupported("a running total of something other than a sum or count")
                running = f"CALCULATE({b}, FILTER({d.every}, {at} <= _last))"
                name = f"Running total {base.label}"
                if c.kind == "CumPct":
                    running = f"DIVIDE({running}, CALCULATE({b}, {d.every}))"
                    name, fmt = f"Running percent of total {base.label}", "p0.00%"
                dax = f"VAR _last = {now}\nRETURN\n    IF(NOT ISBLANK({b}), {running})"
            else:
                if self.gates:
                    raise Unsupported("a moving calculation on a sheet filtered by a parameter")
                self.no_gaps(base, d, rest, nulls=c.kind != "WindowTotal")
                table = quote_table(base.table)
                steps = (f"VAR _now = {now}\n"
                         f"VAR _axis = FILTER({d.every}, NOT ISEMPTY(CALCULATETABLE({table})))\n")
                if c.kind == "WindowTotal":
                    size = c.window[1] - c.window[0] + 1
                    steps += f"VAR _window = TOPN({1 - c.window[0]}, FILTER(_axis, {at} <= _now), {at}, DESC)\n"
                    if c.window[1]:
                        steps += (f"VAR _after = TOPN({c.window[1]}, FILTER(_axis, {at} > _now), {at}, ASC)\n"
                                  "VAR _rows = UNION(_window, _after)\n")
                    rows = "_rows" if c.window[1] else "_window"
                    x = {"Sum": "SUMX", "Avg": "AVERAGEX", "Min": "MINX", "Max": "MAXX"}[c.fn]
                    test = f"ISEMPTY({table})" + (f" || COUNTROWS({rows}) < {size}" if c.whole else "")
                    dax = f"{steps}RETURN\n    IF({test}, BLANK(), {x}({rows}, {b}))"
                    name = f"Moving {c.fn.lower()} {base.label}"
                else:
                    back = -c.window[0]
                    steps += (f"VAR _past = TOPN({back}, FILTER(_axis, {at} < _now), {at}, DESC)\n"
                              f"VAR _then = IF(COUNTROWS(_past) = {back}, CALCULATE({b}, TOPN(1, _past, {at}, ASC)))\n"
                              f"VAR _change = IF(ISBLANK({b}) || ISBLANK(_then), BLANK(), {b} - _then)\n")
                    dax = steps + "RETURN\n    " + ("_change" if c.kind == "Difference" else "DIVIDE(_change, ABS(_then))")
                    name = f"{'Difference' if c.kind == 'Difference' else 'Percent difference'} {base.label}"
                    fmt = "p0.00%" if c.kind == "PctDiff" else fmt
        spec = (c.kind, tuple(f.ref for f in along), tuple(f.ref for f in rest), c)
        key = ("quick", replace(c, along=(), direction=""), base.name, spec[1], title, self.hand_orders(along))
        if key not in self.m.by_key:
            self.m.add_measure(self.ds, key, title or name, dax, fmt, base.table)
        return Field(base.table, self.m.by_key[key], True, title or name, "real", i.column, base.sql, base.homes, calc=spec)

    def one_home(self, fields: list[Field]) -> None:
        # All calculations of a sheet share one query, so it covers the tables of the earlier ones too.
        homes = frozenset(self.calc_tables).union(*(f.homes for f in fields), {h for h, _ in self.filter_homes})
        self.calc_measured |= {f.homes for f in fields if f.measure}
        one = self.m.fields.hosted(self.ds, homes)
        if len(one) != 1 or self.calc_measured - {one}:
            raise Unsupported("a table calculation over fields of several related tables")
        self.calc_home, self.calc_tables = next(iter(one)), sorted(homes)

    def calc_source(self) -> str:
        """The rows behind a table calculation: one table, with the row it leads to in each other table."""
        first = self.source(self.calc_home)
        if len(self.calc_tables) < 2:
            return first
        return links.joined(self.m.links[self.ds], lambda h: f"{{table:{h}}}", self.calc_home, self.calc_tables, first, "INNER")

    def composed(self, i: Instance, c) -> Field:
        """A formula with table calculations in it, such as IF SUM([Sales]) = WINDOW_MAX(SUM([Sales])) THEN "Max" END.

        Each total becomes a measure of its own. Each table calculation is then worked out from those,
        in DAX and in SQL, and the formula around them follows the usual rules.
        In the SQL, {b0} stands for the first total, {part} for PARTITION BY and {order} for the row order.
        A table calculation inside another one is a step: a measure of its own, and {s0} in the SQL.
        """
        fields, col = self.m.fields, self.m.fields.column(i.ds, i.column)
        along, rest = ([self.field(x) for x in xs] for xs in self.runs_along(c))
        if None in along + rest:
            raise Unsupported("a table calculation over a field that was not converted")
        bases: list[Field] = []

        def base(node) -> tuple[Field, str]:
            if self.m.blocked(i.ds, node) or fields.blends(i.ds, node):
                raise Unsupported(f"[{col.caption}] uses a field that could not be converted")
            name = f"Number {len(bases) + 1} behind {col.caption}"
            inner = node.args[0] if isinstance(node, F.Call) and F.is_aggregate(node) else node
            if isinstance(inner, F.Ref):  # the name it would have on a sheet of its own
                words = "" if inner is node else AGG_WORDS.get(node.name, node.name) + " "
                name = words + fields.column(i.ds, inner.name).caption
            f = self.gated(node, name, col.caption, fields.type(i.ds, node), None, i.column)
            if f not in bases:
                bases.append(f)
            self.one_home([f, *along, *rest])
            return f, f"{{b{bases.index(f)}}}"

        steps: list[Field] = []

        def step_of(arg) -> tuple[Field, str]:
            node = change(arg)
            sql, t = self.sql(node), self.dax()
            if sql is None or any(f.sql is None for f in bases):
                raise Unsupported("a table calculation inside another one that has no expected-value rule")
            table = self.m.names.table(self.ds, self.calc_home)
            dax = t.wrap(f"IF({self.no_rows(table)}, BLANK(), {t.agg(node)})")
            for n in t.notes:
                self.v.check(n)
            key = ("step", self.ds, arg, tuple(f.ref for f in along), tuple(f.ref for f in rest), self.state(node), self.hand_orders(along))
            if key not in self.m.by_key:
                self.m.add_measure(self.ds, key, f"Step {len(steps) + 1} of {col.caption}", dax, None, table)
            f = Field(table, self.m.by_key[key], True, col.caption, fields.type(self.ds, arg), i.column, None, frozenset({self.calc_home}),
                      step=(tuple(bases), (*(s.step[1][-1] for s in steps), sql), tuple(along), tuple(rest)))
            if f.kind == "boolean":
                raise Unsupported("a table calculation of a true or false result")
            at = next((n for n, s in enumerate(steps) if s.ref == f.ref), len(steps))
            if at == len(steps):
                steps.append(f)
            return f, f"{{s{at}}}"

        def change(node):
            if isinstance(node, F.Ref) and not fields.is_param(node):
                if node.ds in (None, i.ds) and fields.on_sheet(i.ds, node):
                    return change(fields.tree(i.ds, node.name))
                if not fields.is_agg(i.ds, node.name):
                    raise Unsupported(f"[{col.caption}] reads a row field next to a table calculation")
            elif isinstance(node, F.Call) and F.is_table_calc(node):
                kind, arg, step = typed_part(node)
                f, sql = (None, "") if arg is None else step_of(arg) if fields.on_sheet(i.ds, arg) else base(arg)
                dax, sql = self.calc_part(node, kind, arg, step, f, sql, along, rest)
                counts = kind in ("INDEX", "SIZE", "FIRST", "LAST", "RANK", "WINDOW_COUNT")
                return F.Given(dax, sql, "integer" if counts else "real" if kind == "WINDOW_AVG" else f.kind)
            elif not (isinstance(node, F.Lod) or (isinstance(node, F.Call) and F.is_aggregate(node))):
                return F.rebuild(node, change)
            if isinstance(node, F.Ref) and fields.is_param(node):
                return node
            f, sql = base(node)
            return F.Given(f.ref, sql, f.kind)
        node = change(fields.tree(i.ds, i.column))
        self.one_home([*bases, *along, *rest])
        t = self.dax()
        table = self.m.names.table(self.ds, self.calc_home)
        dax = t.wrap(f"IF({self.no_rows(table)}, BLANK(), {t.agg(node)})")
        for n in t.notes:
            self.v.check(n)
        key = ("composed", self.ds, i.column, tuple(f.ref for f in along), tuple(f.ref for f in rest), self.state(node), self.hand_orders(along))
        if key not in self.m.by_key:
            self.m.add_measure(self.ds, key, col.caption, dax, col.fmt, table)
        sql = self.sql(node) if all(f.sql for f in bases) else None
        spec = ("Composed", key[3], key[4], c, bases, [s.step[1][-1] for s in steps])
        return Field(table, self.m.by_key[key], True, col.caption, fields.type(self.ds, node), i.column, sql,
                     frozenset({self.calc_home}), calc=spec)

    def no_rows(self, table: str, each: bool = False) -> str:
        """DAX that is true where the sheet has no rows. each: for a row of a list, not for the current cell."""
        if not self.gates:
            return f"ISEMPTY(CALCULATETABLE({quote_table(table)}))" if each else f"ISEMPTY({quote_table(table)})"
        key = ("rows", self.ds, table, self.state())  # a filter by parameter works inside measures only
        if key not in self.m.by_key:
            t = self.dax()
            self.m.add_measure(self.ds, key, "Rows that pass the parameter", t.wrap(self.gate(f"COUNTROWS({quote_table(table)})", t)), table=table)
        return f"ISBLANK([{self.m.by_key[key]}])"

    def calc_part(self, call, kind: str, arg, step: int, f: Field | None, v: str, along: list[Field], rest: list[Field]) -> tuple[str, str]:
        """One table calculation of a longer formula, as (DAX, SQL)."""
        self.one_home([*([f] if f else []), *along, *rest])
        table = self.m.names.table(self.ds, self.calc_home)
        spans = [d.every for d in along]
        cells = spans[0] if len(spans) == 1 else f"CROSSJOIN({', '.join(spans)})"
        rows = f"FILTER({cells}, NOT {self.no_rows(table, True)})"
        filled = arg is not None and self.m.fields.fills_empty(self.ds, arg)
        ordered = kind in ("INDEX", "FIRST", "LAST", "LOOKUP") or bool(step)
        if self.gates and (rest and (filled or f is None or ordered) or ordered and along[0].kind != "string"):
            # Whether cells are missing would have to be known for every value of the parameter.
            raise Unsupported("a table calculation that counts rows, on a sheet filtered by a parameter")
        if ordered:
            self.one_order(along, rest)
            # Missing dates do not change a window that goes to the ends of the list or stops at the current row.
            window = kind.startswith("WINDOW_")
            self.no_gaps(f, along[0], rest, nulls=window, dates=not window or any(step))
        elif kind == "SIZE" or filled:
            self.no_missing_cells(along, rest)
        # ALLSELECTED inside a measure sees only the rows of the loop around it. So the inner calculation is worked out
        # over the whole list first, and the window is cut from its results.
        every = f'ADDCOLUMNS({rows}, "@v", {f.ref})' if f and f.step else ""
        if kind == "TOTAL":
            if not (isinstance(arg, F.Call) and arg.name in ("SUM", "COUNT")):
                raise Unsupported("TOTAL of something other than a sum or count")
            return f"CALCULATE({f.ref}, {', '.join(spans)})", f"sum({v}) OVER ({{part}})"
        if kind.startswith("WINDOW_"):
            fn = kind[7:]
            x = {"SUM": "SUMX", "AVG": "AVERAGEX", "MIN": "MINX", "MAX": "MAXX", "COUNT": "COUNTX"}[fn]
            frame, lead, value = "", f"VAR _all = {every} " if every else "", "[@v]" if every else f.ref
            if every:
                rows = "_all"
            if step:
                now, d = self.place_of(along[0])
                a, z = step
                parts = [f"FILTER({rows}, {d} <= _now)" if a is None else f"TOPN({1 - a}, FILTER({rows}, {d} <= _now), {d}, DESC)"]
                if z != 0:
                    parts.append(f"FILTER({rows}, {d} > _now)" if z is None else f"TOPN({z}, FILTER({rows}, {d} > _now), {d}, ASC)")
                rows = parts[0] if len(parts) == 1 else f"UNION({', '.join(parts)})"
                start = "UNBOUNDED PRECEDING" if a is None else f"{-a} PRECEDING"
                frame = f" {{order}} ROWS BETWEEN {start} AND {'UNBOUNDED FOLLOWING' if z is None else f'{z} FOLLOWING'}"
            if step:
                lead = f"VAR _now = {now} " + lead
            dax = f"{x}({rows}, {value})"
            return (f"({lead}RETURN {dax})" if lead else dax,
                    f"{fn.lower()}({f'cast({v} as double precision)' if fn == 'AVG' else v}) OVER ({{part}}{frame})")
        if kind == "SIZE":
            return f"COUNTROWS({rows})", "count(*) OVER ({part})"
        if kind == "RANK":
            style, direction = rank_style(call).split(",")
            if style == "Unique":
                by = ", ".join(["v", *(f"k{len(along) + n}" for n in range(len(rest)))])
                self.v.must_hold.append((f"SELECT count(*) = 0 FROM (SELECT v FROM {self.cells(f, along + rest)} WHERE v IS NOT NULL GROUP BY {by} HAVING count(*) > 1) AS t",
                                         "A rank has ties, and Tableau does not say which comes first."))
            return f"({self.rank_dax(TableCalc('Rank', '', rank=f'{style},{direction}'), f.ref, along)})", rank_sql(style, direction, v, "{part} ")
        now, d = self.place_of(along[0])
        if kind == "LOOKUP" and f.step and step:
            side, far, near = ("<", "DESC", "ASC") if step < 0 else (">", "ASC", "DESC")
            dax = (f"(VAR _now = {now} VAR _all = {every} VAR _steps = TOPN({abs(step)}, FILTER(_all, {d} {side} _now), {d}, {far}) "
                   f"RETURN IF(COUNTROWS(_steps) = {abs(step)}, MAXX(TOPN(1, _steps, {d}, {near}), [@v])))")
            return dax, f"{'lag' if step < 0 else 'lead'}({v}, {abs(step)}) OVER ({{part}} {{order}})"
        if kind == "LOOKUP":
            if step == 0:
                return f.ref, v
            side, far, near = ("<", "DESC", "ASC") if step < 0 else (">", "ASC", "DESC")
            dax = (f"(VAR _now = {now} VAR _steps = TOPN({abs(step)}, FILTER({rows}, {d} {side} _now), {d}, {far}) "
                   f"RETURN IF(COUNTROWS(_steps) = {abs(step)}, CALCULATE({f.ref}, TOPN(1, _steps, {d}, {near}))))")
            return dax, f"{'lag' if step < 0 else 'lead'}({v}, {abs(step)}) OVER ({{part}} {{order}})"
        before = f"(VAR _now = {now} RETURN COUNTROWS(FILTER({rows}, {d} <= _now)))"
        place = "row_number() OVER ({part} {order})"
        return {"INDEX": (before, place), "FIRST": (f"(1 - {before})", f"(1 - {place})"),
                "LAST": (f"(COUNTROWS({rows}) - {before})", f"(count(*) OVER ({{part}}) - {place})")}[kind]

    def by_hand(self, d: Field) -> list[str] | None:
        """The values of a text field in the order that was set by hand."""
        if d.kind != "string":
            return None
        return next((v for i, v in self.ws.orders if i and i.ds == self.ds and i.column == d.column and i.derivation == "None"), None)

    def by_total(self, d: Field) -> tuple[Field, str] | None:
        """The total a field is sorted by, and a minus sign if the largest comes first."""
        for i, direction, by in self.ws.total_orders:
            if i.ds == self.ds and i.column == d.column and i.derivation == "None" and by.ds == self.ds and self.is_measure(by) and not by.table_calc:
                total = self.field(by)
                if total is not None and not total.calc:
                    return total, "-" if direction == "DESC" else ""
        return None

    def hand_orders(self, along: list[Field]) -> tuple:
        return tuple((tuple(self.by_hand(f) or ()), *((t[0].ref, t[1]) if (t := self.by_total(f)) else ())) for f in along)

    def place_of(self, d: Field) -> tuple[str, str]:
        """DAX for where the current cell, and any row of the field, stands in the order."""
        order, total = self.by_hand(d), self.by_total(d)
        if total:
            return (total[1] + total[0].ref,) * 2
        if order is None:
            return f"MAX({d.ref})", d.ref
        arms = ", ".join(f"{text(v)}, {n + 1}" for n, v in enumerate(order))
        return f"MAXX(VALUES({d.ref}), SWITCH({d.ref}, {arms}))", f"SWITCH({d.ref}, {arms})"

    def place_sql(self, d: Field, column: str, total: str = "") -> str:
        """total: the column that holds the total the field is sorted by."""
        order, by = self.by_hand(d), self.by_total(d)
        if by:
            return by[1] + total
        if order is None:
            return column
        arms = " ".join("WHEN '" + v.replace("'", "''") + f"' THEN {n + 1}" for n, v in enumerate(order))
        return f"(CASE {column} {arms} END)"

    def one_order(self, along: list[Field], rest: list[Field]) -> None:
        """A calculation that goes from row to row needs one field with an order both tools share."""
        d, col = along[0], self.m.fields.column(self.ds, along[0].column)
        if any(i.column in [f.column for f in along] and kind == "natural-sort" and way == "DESC" for i, kind, way in self.ws.sorts):
            raise Unsupported("a running or moving calculation along values sorted from last to first")
        order, total = self.by_hand(d), self.by_total(d)
        if total and len(along) == 1 and not rest:
            self.one_home([total[0], d])
            self.v.must_hold.append((f"SELECT count(v) = count(*) AND count(distinct v) = count(*) FROM {self.cells(total[0], [d])}",
                                     "A calculation follows an order by a total, and two totals are equal or one is empty."))
            if self.gates or self.m.fields.uses_param(self.ds, total[0].column):
                self.v.check("Its order follows a total that changes with a parameter. If two totals are equal, the order can differ from Tableau.")
            return
        if total:
            raise Unsupported("a running or moving calculation on several fields, sorted by a total")
        if order and len(along) == 1 and not col.aliases:
            if len({v.lower().rstrip() for v in order}) != len(order):
                raise Unsupported("an order set by hand whose values differ only by upper or lower case")
            self.v.must_hold.append((f"SELECT count(*) = 0 FROM {self.cells(None, [d])} WHERE {self.place_sql(d, 'k0')} IS NULL",
                                     "A calculation follows an order set by hand, and some values are not in it."))
            return
        if len(along) > 1 or d.kind not in ("integer", "real", "date", "datetime", "string") or col.aliases:
            raise Unsupported("a running or moving calculation along several fields or along renamed values, because the order can differ")
        if self.ws.sorted or col.sorted:
            raise Unsupported("a running or moving calculation on a sheet with its own sort order")
        if d.kind == "string":
            # Tableau and Power BI treat digits, signs, accents and capitals differently, so none of them may matter.
            self.v.must_hold.append((f"SELECT count(k0) = count(*) AND coalesce(bool_and(k0 ~ '^[A-Za-z]+( [A-Za-z]+)*$' AND exact = loose), true) FROM (SELECT k0, "
                                     f"row_number() OVER (ORDER BY k0 COLLATE \"binary\") AS exact, rank() OVER (ORDER BY lower(k0) COLLATE \"binary\") AS loose FROM {self.cells(None, [d])}) AS t",
                                     "A calculation runs along text in alphabetical order, and Power BI could sort these values differently."))

    def rank_dax(self, c, b: str, along: list[Field]) -> str:
        """Count the values that come before this one. Empty values get no rank, as in Tableau."""
        style, direction = c.rank.split(",")
        sign = ">" if direction == "Descending" else "<"
        rows = along[0].every if len(along) == 1 else f"CROSSJOIN({', '.join(f.every for f in along)})"

        def before(test):
            return f"FILTER({rows}, NOT ISBLANK({b}) && {b} {test} _v)"
        if style == "Dense":
            count = f'COUNTROWS(DISTINCT(SELECTCOLUMNS({before(sign)}, "v", {b}))) + 1'
        else:
            count = f"COUNTROWS({before(sign + '=')})" if style == "ModifiedCompetition" else f"COUNTROWS({before(sign)}) + 1"
        return f"VAR _v = {b}\nRETURN\n    IF(ISBLANK(_v), BLANK(), {count})"

    def cells(self, base: Field | None, dims: list[Field]) -> str:
        """SQL of the cells of the sheet: its fields as k0, k1 and so on, and the number as v."""
        if base and base.step:
            bases, steps, along, rest = base.step
            every = [*along, *rest]
            if any(f.sql is None for f in [*every, *bases]) or None in self.where:
                raise Unsupported("a moving calculation whose rows could not be counted")
            total = self.by_total(along[0])
            columns = [*(f"{f.sql} AS k{n}" for n, f in enumerate(every)), *(f"{b.sql} AS x{n}" for n, b in enumerate(bases)),
                       *([f"{total[0].sql} AS s0"] if total else [])]
            source = (f"(SELECT {', '.join(columns)} FROM {self.calc_source()}{' WHERE ' + ' AND '.join(self.where) if self.where else ''}"
                      f" GROUP BY {', '.join(str(n + 1) for n in range(len(every)))}) AS b")
            part = f"PARTITION BY {', '.join(f'b.k{len(along) + n}' for n in range(len(rest)))}" if rest else ""
            order = f"ORDER BY {self.place_sql(along[0], 'b.k0', 'b.s0')}"
            for k, sql in enumerate(steps):
                source = f"(SELECT b.*, {fill(sql, part, order, 'x', 'y')} AS y{k} FROM {source}) AS b"
            at = {f.ref: n for n, f in enumerate(every)}
            return f"(SELECT {', '.join(f'b.k{at[f.ref]} AS k{n}' for n, f in enumerate(dims))}, b.y{len(steps) - 1} AS v FROM {source}) AS c"
        if any(f.sql is None for f in [*dims, *([base] if base else [])]) or None in self.where:
            raise Unsupported("a moving calculation whose rows could not be counted")
        return (f"(SELECT {', '.join(f'{f.sql} AS k{n}' for n, f in enumerate(dims))}, {base.sql if base else 'count(*)'} AS v FROM {self.calc_source()}"
                f"{' WHERE ' + ' AND '.join(self.where) if self.where else ''} GROUP BY {', '.join(str(n + 1) for n in range(len(dims)))}) AS c")

    def no_missing_cells(self, along: list[Field], rest: list[Field]) -> None:
        dims = [*along, *rest]
        if len(dims) < 2:
            return
        cells = self.cells(None, dims)
        full = " * ".join(f"(SELECT count(*) FROM (SELECT DISTINCT k{n} FROM {cells}) AS d{n})" for n in range(len(dims)))
        self.v.must_hold.append((f"SELECT (SELECT count(*) FROM {cells}) = {full}",
                                 "A table calculation runs over a table with missing cells, which Tableau may fill."))

    def no_gaps(self, base: Field | None, d: Field, rest: list[Field], nulls: bool, dates: bool = True) -> None:
        """Tableau can fill gaps in a table before it counts rows back. Refuse a sheet with gaps instead of guessing."""
        cells = self.cells(base, [d, *rest])
        self.v.must_hold.append((f"SELECT count(k0) = count(*) FROM {cells}", "A moving calculation runs over an empty date or number."))
        if rest:
            self.no_missing_cells([d], rest)
        if nulls:
            self.v.must_hold.append((f"SELECT count(v) = count(*) FROM {cells}", "A calculation that goes from row to row reads an empty number."))
        if not dates:
            return
        how = next((i.derivation for i in self.runs_along_shown(d)), "None")
        months = "extract(year from k0) * 12 + extract(month from k0)"
        step = {"Year": "k0", "Quarter": "k0", "Month": "k0", "Day": "k0", "Year-Trunc": "extract(year from k0)",
                "Quarter-Trunc": "extract(year from k0) * 4 + extract(quarter from k0)", "Month-Trunc": months,
                "Day-Trunc": "cast(k0 as date) - DATE '1900-01-01'",
                "Week": "k0", "Week-Trunc": "(cast(k0 as date) - DATE '1900-01-01') / 7",
                "None": "k0 - DATE '1900-01-01'" if d.kind == "date" else None if d.kind != "datetime" else ""}.get(how, "")
        if step == "":
            raise Unsupported("a moving calculation along times")
        if step:
            self.v.must_hold.append((f"SELECT coalesce(count(distinct {step}) = max({step}) - min({step}) + 1, true) FROM {cells}",
                                     "A moving calculation runs over dates with gaps, which Tableau may fill."))

    def runs_along_shown(self, f: Field) -> list[Instance]:
        return [i for i in self.ws.rows + self.ws.cols + [e for _, e in self.ws.encodings]
                if not i.special and i.ds == self.ds and i.column == f.column and not self.is_measure(i)
                and self.field(i).ref == f.ref]

    def unique_ranks(self, sql: str, fields: list[Field]) -> None:
        """A rank without ties is only certain when no two numbers are equal."""
        for n, f in enumerate(fields):
            if f.calc and f.calc[3].rank.startswith("Unique"):
                part = [f"c{k}" for k, d in enumerate(fields) if d.ref in f.calc[2]]
                self.v.must_hold.append((f"SELECT count(*) = 0 FROM (SELECT c{n} FROM ({sql}) AS r WHERE c{n} IS NOT NULL GROUP BY {', '.join(part + [f'c{n}'])} HAVING count(*) > 1) AS t",
                                         "A rank has ties, and Tableau does not say which comes first."))

    def calcs_fit(self) -> None:
        """A table calculation is right only if the visual shows exactly the fields it was built for."""
        shown = {f.ref for f in self.v.fields() if not f.measure}
        for f in self.v.fields() + [k for k, _ in self.calc_keeps]:
            if f.calc and set(f.calc[1]) | set(f.calc[2]) != shown and self.v.status != "manual":
                self.v.manual("A table calculation runs over fields that this visual does not show.")
        if any(f.hidden and k.ref not in shown for k, f in self.calc_keeps if not k.measure):
            self.v.manual("It hides values of a field that this visual does not show.")

    def lods_fit(self, node) -> None:
        """INCLUDE and EXCLUDE depend on the fields of the sheet. Refuse sheets where Power BI could see other fields than Tableau."""
        lods = self.m.fields.sheet_lods(self.ds, node)
        if not lods:
            return
        shown = self.ws.rows + self.ws.cols + [e for _, e in self.ws.encodings]
        if self.joins or any(i.table_calc for i in shown + [f.field for f in self.ws.filters]):
            raise Unsupported("an INCLUDE or EXCLUDE formula on a sheet with a blend or a table calculation")
        out = {d for n in lods if n.kind == "EXCLUDE" for d in n.dims}
        if out and (self.gates or self.late):
            raise Unsupported("an EXCLUDE formula on a sheet filtered by a parameter, by today's date or before a FIXED formula")
        columns = {d: self.dax().key(d) for d in out}
        for i in shown:
            if i.special or i.ds != self.ds or self.is_measure(i) or not out:
                continue
            tree, f = self.tree(i), self.field(i)
            if f is None or any((d == tree) != (f.ref == c) or (d == tree) != (f.sql == self.sql(d)) for d, c in columns.items()):
                raise Unsupported("an EXCLUDE formula whose field is shown in another form")

    def gated(self, node, name: str, label: str, kind: str, fmt=None, column: str = "") -> Field:
        """A measure that also applies the sheet's parameter-driven filters."""
        self.lods_fit(node)
        key = ("sheet", self.ds, node, self.state(node))
        homes = self.homes(node)
        table = self.m.names.table(self.ds, next(iter(homes)) if len(homes) == 1 else "")
        if key not in self.m.by_key:
            t = self.dax()
            dax = self.gate(t.agg(node), t)
            for n in t.notes:
                self.v.check(n)
            taken = name.lower() in self.m.names.taken_measures
            self.m.add_measure(self.ds, key, name + (" (this sheet's filter)" if taken and key[3] else ""), t.wrap(dax), fmt, table)
        once = self.once(node)
        return Field(table, self.m.by_key[key], True, label, kind, column, None if once else self.after(self.sql(node, self.onces, self.lods)), homes, once=self.after(once) if once else None)

    def cell_text(self, i: Instance) -> Field | None:
        """A category shown as text in a grid cell."""
        plain = self.field(i)
        if plain is None or plain.measure:
            return plain
        if any(isinstance(g, OnAxis) and g.ref == plain.ref for g in self.gates):
            self.v.manual(f"Not converted: [{plain.label}] reads a parameter and is shown as text in a cell.")
            return None
        key = ("text", self.ds, plain.name, self.state())
        if key not in self.m.by_key:
            t = self.dax()
            dax = f"CONCATENATEX(VALUES({plain.ref}), {plain.ref}, UNICHAR(10), {plain.ref})"
            self.m.add_measure(self.ds, key, plain.label + " (text)", t.wrap(self.gate(dax, t)), table=plain.table)
        sql = f"string_agg(distinct cast({plain.sql} as text), '\n')" if plain.sql else None
        return Field(plain.table, self.m.by_key[key], True, plain.label, "string", i.column, sql, plain.homes, text_list=True)

    # ---- filters ---------------------------------------------------------------

    def filters(self) -> None:
        for f in self.ws.filters:
            i = f.field
            if f.detail == "action":
                self.v.check("A dashboard action filters this sheet. " + (
                    "Power BI cross-filtering replaces it." if f.kind == "all" else
                    "The selection saved in the workbook is kept as a fixed filter."))
            if f.detail == "tooltip":
                self.v.check("Tableau shows this sheet as a tooltip, for the mark the reader points at. Here it is a page of its own"
                             + (", with the selection saved in the workbook." if f.kind != "all" else "."))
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
        if f.kind == "unsupported":
            col = self.m.wb.datasources[i.ds].columns.get(i.column)
            raise Unsupported(f"{f.detail} on [{col.caption if col else i.column}]")
        col = self.m.fields.column(i.ds, i.column)
        if i.table_calc:  # worked out last, so made after all other filters are read
            self.calc_filters.append(f)
            return
        shown = self.ws.rows + self.ws.cols + [e for _, e in self.ws.encodings]
        if f.hidden and any(x.table_calc for x in shown + [x.field for x in self.ws.filters]):
            self.calc_filters.append(f)
            return
        bad = None if self.m.fields.blends(i.ds, F.Ref(i.column)) else self.m.blocked(i.ds, F.Ref(i.column))
        if bad:
            raise Unsupported(f"[{bad}] could not be converted")
        if f.kind == "top":
            return self.top(f, col)
        if f.kind == "relative":
            f = self.relative(f, col)
        node = self.by_condition(f, col) if f.kind == "test" else condition(self.tree(i), f, self.m.fields.type(i.ds, self.tree(i)))
        if self.is_measure(i):
            return self.total_filter(f, node, col)
        self.where.append(self.sql(node))
        if f.context:
            # A FIXED formula inside the context filter itself is worked out before it, over all rows.
            self.where[-1] = self.where[-1] and self.where[-1].replace("{fixed:", "{table:")
            self.context.append((self.m.fields.home(self.ds, F.Ref(i.column)) if self.many else "", self.where[-1]))
        no_blanks = f.kind == "range" or (f.kind == "relative" and not f.period.null) or (f.kind == "in" and None not in f.values)
        self.filter_homes.append((self.m.fields.home(self.ds, F.Ref(i.column)), no_blanks))
        late = self.late and not f.context and self.m.fields.holds_lod(i.ds, F.Ref(i.column))
        if late:
            self.where[-1] = self.after(self.where[-1])
        if late or self.m.fields.uses_param(i.ds, i.column) or f.kind in ("relative", "notrange", "test"):
            self.gates.append(node)
            return
        target = self.field(Instance(i.ds, i.column, i.derivation, i.type))
        if target is None:
            raise Unsupported(f"the field [{col.caption}] was not converted")
        raw = self.m.names.columns[(i.ds, i.column)]
        if i.derivation == "None":
            target = Field(target.table, raw, False, target.label, col.datatype, i.column)
        self.v.filters.append(VisualFilter(target, f.kind, f.values, f.low, f.high))

    def by_condition(self, f, col):
        """A filter set by a formula. A total is worked out for each value of the field, before the other filters, as in Tableau."""
        i, node = f.field, F.parse(f.test)
        used = [n.name for n in F.walk(node) if isinstance(n, F.Ref) and not self.m.fields.is_param(n)]
        if i.derivation != "None" or self.is_measure(i) or self.m.fields.type(i.ds, node) != "boolean":
            raise Unsupported(f"a condition on [{col.caption}]")
        bad = self.m.blocked(i.ds, node)
        if bad or self.m.fields.blends(i.ds, node):
            raise Unsupported(f"a condition on [{col.caption}] that uses a field that could not be converted")
        if not self.m.fields.node_is_agg(i.ds, node):
            if set(used) - {i.column}:
                raise Unsupported(f"a condition on [{col.caption}] that reads another field of the row")
            return node
        if any(x.context and x is not f for x in self.ws.filters) or any(isinstance(n, F.Call) and F.is_table_calc(n) for n in self.whole(node)):
            raise Unsupported(f"a condition on a total for each [{col.caption}], together with a context filter or a table calculation")
        return F.Lod("FIXED", (F.Ref(i.column),), node)

    def relative(self, f, col):
        """A filter such as "last 3 months". With a fixed day it is a plain range of dates.

        Sources disagree on whether "include-future" keeps the current period to its end or only to the day.
        So the data must have no shown rows in between, and then both give the same numbers.
        """
        i, p = f.field, f.period
        kind = self.m.fields.type(i.ds, F.Ref(i.column))
        if i.derivation != "None" or kind not in ("date", "datetime") or self.is_measure(i):
            raise Unsupported(f"this form of a relative date filter on [{col.caption}]")
        if p.part == "week" and not self.m.wb.datasources[i.ds].week_start and SUNDAY not in self.v.notes:
            self.v.check(SUNDAY)
        if p.last == 0 and p.part != "day":
            low, high = period_ends(replace(p, whole=False))[1], period_ends(replace(p, whole=True))[1]
            self.unclear.append((F.Ref(i.column), F.Bin("AND", F.Bin(">=", F.Ref(i.column), low), F.Bin("<", F.Ref(i.column), high)), col.caption, len(self.where)))
            if p.anchor is None:
                self.v.check(f"It keeps the current {p.part} of [{col.caption}]. If the data gets dates later than today, check whether they should show.")
        if p.anchor and kind == "date" and not p.null and p.part != "week":
            low, high = fixed_days(p)
            return replace(f, kind="range", low=f"#{low}#", high=f"#{high}#")
        return f

    def no_later_rows(self) -> None:
        """The test behind relative date filters, made when all filters of the sheet are known."""
        for ref, between, caption, own in self.unclear:
            home = self.m.fields.home(self.ds, ref) if self.many else ""
            tests = [self.sql(between), *([] if self.many else self.where[:own] + self.where[own + 1:])]
            if None in tests:
                raise Unsupported(f"the relative date filter on [{caption}], because its current period could not be tested")
            self.v.must_hold.append((f"SELECT count(*) = 0 FROM {self.source(home)} WHERE {' AND '.join(tests)}",
                                     f"The relative date filter on [{caption}] may or may not keep the dates after its day, and the data has such dates."))

    def total_filter(self, f, node, col) -> None:
        """Keep the rows of the visual whose total passes."""
        bad = self.m.blocked(self.ds, node)
        if bad or self.m.fields.blends(self.ds, node) or any(isinstance(n, F.Call) and F.is_table_calc(n) for n in self.whole(node)):
            raise Unsupported(f"a filter on the total of [{col.caption}]")
        # A later filter can add a condition to every measure, so the measure is made after all filters are read.
        self.totals.append((node, col))

    def make_total_filters(self) -> None:
        try:
            self.no_later_rows()
        except (Unsupported, F.FormulaError) as e:
            self.v.manual(f"A filter was not converted: {e}.")
        for node, col in self.totals:
            try:
                f = self.gated(F.If(((node, F.Lit(1, "integer")),), None), f"Filter on {col.caption}", "keep", "integer")
                self.v.filters.append(VisualFilter(f, "total"))
                self.keeps.append(f)
            except (Unsupported, F.FormulaError) as e:
                self.v.manual(f"A filter was not converted: {e}.")
        for f in self.calc_filters:
            try:
                self.v.filters.append(VisualFilter(self.calc_filter(f), "total"))
            except (Unsupported, F.FormulaError) as e:
                self.v.manual(f"A filter was not converted: {e}.")

    def calc_filter(self, f) -> Field:
        """A measure that is 1 where a table calculation passes. Tableau hides the others after everything is worked out."""
        i = f.field
        col = self.m.fields.column(i.ds, i.column)
        if self.gates and ((f.kind == "in" and None in f.values) or (f.kind == "notin" and None not in f.values)):
            raise Unsupported(f"a filter that keeps empty values of [{col.caption}], on a sheet filtered by a parameter")
        if f.hidden and i not in self.ws.rows + self.ws.cols and i not in self.ws.beside_text:
            raise Unsupported(f"hidden values of [{col.caption}], which is not on an axis")
        value = self.field(i) if f.hidden else self.quick_calc(i)
        if value is None:
            raise Unsupported(f"the field [{col.caption}] was not converted")
        node = condition(F.Given(value.ref if value.measure else f"SELECTEDVALUE({value.ref})", "", value.kind), f, value.kind)
        key = ("keep", value.ref, node)
        if key not in self.m.by_key:
            t = ToDax(self.m.fields, self.m.names, self.ds, inline=True)
            test = t.agg(F.If(((node, F.Lit(1, "integer")),), None))
            self.m.add_measure(self.ds, key, f"Filter on {col.caption}", f"IF(ISEMPTY({quote_table(value.table)}), BLANK(), {test})", table=value.table)
        self.calc_keeps.append((value, f))
        return Field(value.table, self.m.by_key[key], True, "keep", "integer", i.column, homes=value.homes)

    def hide_rows(self) -> None:
        """Empty the numbers a filter removes, where a filter on the visual would give a different result.

        In a matrix Power BI applies such a filter to whole rows, not to cells. And it can change what
        the table calculations of the visual run over. A cell without any number is not shown.
        """
        v, keeps = self.v, [f.field for f in self.v.filters if f.kind == "total"]
        if not keeps or not (v.type == "pivotTable" or any(f.calc for f in v.fields())):
            return
        v.filters = [f for f in v.filters if f.kind != "total"]
        test = " && ".join(f"{k.ref} = 1" for k in keeps)

        def shown(f: Field) -> Field:
            key = ("shown", f.ref, test)
            if key not in self.m.by_key:
                self.m.add_measure(self.ds, key, f"{f.name} (filtered)", f"IF({test}, {f.ref})", self.m.formats.get(f.name), f.table)
            return replace(f, name=self.m.by_key[key])
        v.roles = {role: [shown(f) if f.measure else f for f in fs] for role, fs in v.roles.items()}
        if v.gradient and v.gradient.measure:
            v.gradient = shown(v.gradient)

    def top(self, f, col) -> None:
        """Keep the N values with the largest total.

        Tableau picks them before it applies the sheet's other filters, so the
        place of each value is worked out over the whole table.
        """
        i = f.field
        count, expression, smallest = f.top
        param = FIELD.search(count)
        first = [x for x in self.ws.filters if x is not f and x.context and x.kind != "all"]
        if i.derivation != "None" or self.joins:
            raise Unsupported("a top filter over blends or date parts")
        if f.context or any(x.kind == "top" and x is not f for x in self.ws.filters):
            raise Unsupported("a top filter in the context, or together with another top filter")
        node = F.parse(expression)
        if (self.m.fields.uses_param(i.ds, i.column)
                or self.m.blocked(self.ds, node) or self.m.blocked(self.ds, F.Ref(i.column))
                or not self.m.fields.node_is_agg(self.ds, node)
                or any(isinstance(n, F.Lod) and n.kind not in ("FIXED", "TABLE") for n in self.whole(node))):
            raise Unsupported(f"the order of the top filter on [{col.caption}]")
        if param:
            p = self.m.wb.parameters.get(bare("[" + param.group(2) + "]"))
            if param.group(1) != "Parameters" or p is None or p.datatype != "integer":
                raise Unsupported(f"the size of the top filter on [{col.caption}]")
            size = F.Ref(p.name, "Parameters")
        elif count.isdigit() and int(count):
            size = F.Lit(int(count), "integer")
        else:
            raise Unsupported(f"the size of the top filter on [{col.caption}]")
        home = self.m.fields.home(self.ds, F.Ref(i.column))
        rows = self.source(home)  # what the total is worked out on
        if self.many and self.homes(node) != {home}:
            used = self.homes(node) | {home}
            if len(self.homes(node)) != 1 or self.m.fields.hosted(self.ds, used) != self.homes(node):
                raise Unsupported("a top filter ordered by a total of another related table, whose rows do not each lead to one value")
            start = next(iter(self.homes(node)))
            rows = links.joined(self.m.links[self.ds], lambda h: f"{{table:{h}}}", start, [home], self.source(start), "INNER")
        kept = tuple(self.first_condition(x) for x in first)
        if kept:
            if any(isinstance(n, F.Lod) for x in (node, *kept) for n in self.whole(x)):
                raise Unsupported("a top filter after a context filter, with a FIXED formula")
            if self.many and any(self.homes(x) != {home} for x in (node, *kept)):
                raise Unsupported("a top filter after a context filter, with fields of several related tables")
            tests = [self.sql(x) for x in kept]
            if None in tests:
                raise Unsupported("a top filter after a context filter that has no expected-value rule")
            rows += f" WHERE {' AND '.join(tests)}"
        table = quote_table(self.m.names.table(self.ds, home))
        # The order changes with a parameter, or it reads FIXED columns, which a column of places could not (each would wait for the other).
        moving = (bool(kept) or self.m.fields.node_uses_param(self.ds, node)
                  or any(isinstance(n, F.Lod) and n.dims for n in self.whole(node)))
        cleared = "ALL()" if self.many and self.homes(node) != {home} else f"ALL({table})"
        raw = quote_column(self.m.names.columns[(i.ds, i.column)])
        key = ("top", self.ds, i.column, node, smallest)
        if not moving and key not in self.m.by_key:
            t = ToDax(self.m.fields, self.m.names, self.ds)

            def total(value):
                return f"CALCULATE({t.agg(node)}, {cleared}, TREATAS({{{value}}}, {table}{raw}))"
            dax = (f"VAR _own = {table}{raw}\nVAR _total = {total('_own')}\nRETURN\n    IF(ISBLANK(_total), BLANK(), "
                   f"COUNTROWS(FILTER(ALL({table}{raw}), VAR _other = {table}{raw} RETURN {total('_other')} {'<' if smallest else '>'} _total)) + 1)")
            self.m.by_key[key] = self.m.names.new_column(self.m.names.table(self.ds, home), f"Place of {col.caption} by {expression}{' from the bottom' if smallest else ''}".replace("[", "").replace("]", ""))
            self.m.add_column(self.m.names.table(self.ds, home), self.m.by_key[key], t.wrap(dax), "integer")
        own, total_sql = self.sql(F.Ref(i.column)), self.sql(node)
        if own is None or total_sql is None:
            raise Unsupported(f"the top filter on [{col.caption}], because ties could not be looked for")
        places = (f"(SELECT {own} AS m, CASE WHEN {total_sql} IS NOT NULL THEN rank() OVER (ORDER BY {total_sql} {'ASC' if smallest else 'DESC'} NULLS LAST) END AS place "
                  f"FROM {rows} GROUP BY 1) AS places")
        place = F.Given("" if moving else f"{table}{quote_column(self.m.by_key[key])}", f"(SELECT place FROM {places} WHERE m IS NOT DISTINCT FROM {own})", "integer", home if self.many else "")
        test = F.Bin("<=", place, size)
        n = self.sql(size)
        self.v.must_hold.append((f"SELECT count(*) = least({n}, (SELECT count(place) FROM {places})) FROM {places} WHERE place <= {n}",
                                 f"The top filter on [{col.caption}] has a tie for the last place, and Tableau does not say which one it keeps."))
        if smallest:
            self.v.must_hold.append((f"SELECT count(place) = count(*) FROM {places}",
                                     f"The bottom filter on [{col.caption}] meets values without a total, and Tableau does not say where they stand."))
        self.v.must_hold.append((f"SELECT count(*) = 0 FROM {places} WHERE place <= {n} AND m IS NULL",
                                 f"The top filter on [{col.caption}] would keep the empty value."))
        self.where.append(self.sql(test))
        self.filter_homes.append((home, True))
        if moving:
            self.gates.append(TopSet(node, table + raw, size, kept, smallest))
        elif param:
            self.gates.append(test)
        else:
            field_ = Field(self.m.names.table(self.ds, home), self.m.by_key[key], False, f"Place of {col.caption}", "integer", i.column)
            self.v.filters.append(VisualFilter(field_, "range", low="1", high=count))

    def first_condition(self, f):
        """A context filter as a formula, for what Tableau works out after it."""
        i = f.field
        if i.special or i.ds != self.ds or i.table_calc or self.is_measure(i) or f.kind not in ("in", "notin", "range", "notrange") or self.m.blocked(self.ds, F.Ref(i.column)):
            raise Unsupported("a top filter after this kind of context filter")
        node = self.tree(i)
        return condition(node, f, self.m.fields.type(self.ds, node))

    def whole(self, node):
        """Every part of a formula, following the formulas it uses."""
        for n in F.walk(node):
            yield n
            if isinstance(n, F.Ref) and not self.m.fields.is_param(n) and self.m.fields.tree(self.ds, n.name) is not None:
                yield from self.whole(self.m.fields.tree(self.ds, n.name))

    # ---- layout ------------------------------------------------------------------

    def measure_names(self) -> list[Instance]:
        """Measures behind Tableau's Measure Names / Measure Values."""
        out = []
        for f in self.ws.filters:
            if f.field.special == "measure_names" and f.kind == "in":
                for v in f.values:
                    m = FIELD.search(re.sub(r"\\(.)", r"\1", v or ""))  # \% stands for %
                    if m:
                        out.append(self.lookup(m.group(1), bare("[" + m.group(2) + "]")))
        return [x for x in out if x]

    def lookup(self, ds: str, name: str) -> Instance | None:
        if f"[{ds}].[{name}]" in self.ws.defined:
            return self.ws.defined[f"[{ds}].[{name}]"]
        prefix, name = (ROWS_OF, name[len(ROWS_OF):]) if name.startswith(ROWS_OF) else ("", name)
        m = re.match(r"^([a-z]+):(.*):([a-z]+)$", name)
        if not m:
            return Instance(ds, prefix + name)
        short = {"sum": "Sum", "avg": "Avg", "min": "Min", "max": "Max", "cnt": "Count", "ctd": "CountD",
                 "med": "Median", "attr": "Attribute", "usr": "User", "none": "None"}.get(m.group(1))
        if short is None:
            self.v.manual(f"Measure '{name}' uses an aggregation that is not converted yet.")
            return None
        return Instance(ds, prefix + m.group(2), short)

    def layout(self) -> None:
        ws, v = self.ws, self.v
        shelf = [i for i in ws.rows + ws.cols]
        uses_values = any(i.special == "measure_values" for i in shelf + [e for _, e in ws.encodings])
        r_dim = [i for i in ws.rows if not i.special and not self.axis(i)]
        c_dim = [i for i in ws.cols if not i.special and not self.axis(i)]
        r_mea = [i for i in ws.rows if self.axis(i)]
        c_mea = [i for i in ws.cols if self.axis(i)]
        enc = {}
        for tag, i in ws.encodings:
            if not i.special:
                enc.setdefault(tag, []).append(i)
        values = self.measure_names() if uses_values else []
        if uses_values and not values:
            v.manual("The list of measures shown on this sheet could not be read.")
        if any(tag == "wedge-size" and i.special == "measure_values" for tag, i in ws.encodings):
            enc["wedge-size"] = list(values)  # a slice for each number
        on_axis = any(i.special == "measure_values" for i in shelf)
        if on_axis:
            (r_mea if any(i.special == "measure_values" for i in ws.rows) else c_mea).extend(values)
        marks = set(ws.marks)
        # Tableau authors draw an empty axis, such as MIN(1), to hold text or shapes in place.
        empty = [i for i in r_mea + c_mea if self.placeholder(i)]
        if empty:
            r_mea, c_mea = ([i for i in x if i not in empty] for x in (r_mea, c_mea))
            v.looks.append("An axis with one fixed value only holds the layout in Tableau, so it is left out.")

        if any(i.special == "generated" for i in shelf):
            self.map(shelf, enc, marks)
        elif marks == {"Pie"} and enc.get("wedge-size") and not r_mea and not c_mea:
            if r_dim or c_dim:
                v.manual("Several pies on one sheet are not converted yet.")
            self.chart(enc["wedge-size"], [], [], enc, True, marks)
        elif not r_mea and not c_mea:
            self.text_table(r_dim, c_dim, enc, values)
        elif r_mea and c_mea:
            self.scatter(r_mea, c_mea, r_dim + c_dim, enc)
            if ws.has_map and self.place(r_mea[0]) == "Latitude" and self.place(c_mea[0]) == "Longitude" and v.roles.get("Category"):
                v.type = "azureMap"
                v.looks.append("The map is drawn by Azure Maps, which must be allowed in Power BI.")
        else:
            self.chart(r_mea or c_mea, c_dim if r_mea else r_dim, r_dim if r_mea else c_dim, enc, bool(r_mea), marks)
        self.constants([i for i in shelf + [e for _, e in ws.encodings] + values if not i.special])
        self.tooltips(enc)
        if v.type in ("tableEx", "pivotTable", "azureMap"):
            self.gate_rows()
        unusual = marks - {"Automatic", "Text", "Bar", "Line", "Area", "Circle", "Shape", "Square", "Pie"}
        if v.type == "azureMap" and v.filled:
            unusual -= {"Multipolygon"}
        if unusual:
            v.manual(f"The {', '.join(sorted(unusual))} mark has no matching visual yet.")

    def axis(self, i: Instance) -> bool:
        """True for a measure drawn as an axis, not one written as a label."""
        return not i.special and self.is_measure(i) and i.type == "quantitative"

    def constants(self, shown) -> None:
        """Refuse the sum of a constant beside categories, over related tables: how often it counts there is not known."""
        if not self.many or all(i.ds == "Parameters" or self.is_measure(i) or self.has_one_value(i) for i in shown):
            return
        for i in shown:
            if i.ds != self.ds or not self.is_measure(i) or self.placeholder(i):
                continue
            try:
                parts = list(self.whole(self.tree(i)))
            except F.FormulaError:
                continue  # a missing field, already reported
            for n in parts:
                if (isinstance(n, F.Call) and n.name in ("SUM", "COUNT") and self.m.fields.free(self.ds, n.args[0])
                        and not (n.name == "SUM" and self.m.fields.is_zero(self.ds, n.args[0]))):
                    self.v.manual("It totals a constant beside categories, in a source of several related tables. How often Tableau counts it is not known.")
                    return

    def placeholder(self, i: Instance) -> bool:
        """An axis that is the same number everywhere."""
        if i.ds != self.ds or i.table_calc or i.special:
            return False
        node = F.Ref(i.column)
        try:
            if self.m.fields.uses_param(i.ds, i.column) or i.derivation not in ("User", "Min", "Max", "Avg", "Attribute"):
                return False
            return self.m.fields.free(i.ds, node)
        except F.FormulaError:
            return False

    def add(self, role: str, *instances) -> None:
        have = self.v.roles.setdefault(role, [])
        for i in instances:
            f = i if i is None or isinstance(i, Field) else self.field(i)  # None: already reported
            if f and (f.table, f.name) not in [(h.table, h.name) for h in have]:
                have.append(f)

    def text_table(self, rows, cols, enc, values) -> None:
        v = self.v
        text = enc.get("text", []) + values
        for i in enc.get("color", []):
            v.looks.append(CELL_COLOURS)
            if self.is_measure(i) and not text:
                text = [i]
        placed = {(i.column, i.derivation) for i in rows + cols + text}
        split = [i for i in dict.fromkeys(i for t in ("lod", "color", "shape", "size") for i in enc.get(t, []))
                 if not self.is_measure(i) and (i.column, i.derivation) not in placed and not self.has_one_value(i)]
        if any(self.is_measure(i) for i in text):
            beside = [i for i in split if i in self.ws.beside_text]
            if beside:  # Tableau writes one number for each of its values
                rows = rows + beside
                v.looks.append("Tableau splits the numbers by a field it does not write. It is a column of its own here.")
            if len(beside) < len(split):  # such as the ring around a total
                v.looks.append("Tableau draws other marks beside these numbers, split by another field. They are not shown here.")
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
        homes = frozenset().union(*(f.homes for f in fields if not f.measure))
        across = len(homes) > 1 and not any(f.measure for f in fields)
        if (self.gates and any(not f.measure for f in fields)) or across:
            counted = F.Lit(1, "integer")
            if self.many:
                ks = self.m.links.get(self.ds, [])
                try:
                    good = [h for h in sorted(homes) if all(links.only_matches(ks, h, o) for o in homes)]
                except Unsupported:
                    good = []
                if not good:
                    self.v.manual("It lists fields from related tables whose rows do not all match.")
                    return
                counted = F.Ref(ROWS_OF + good[0])
            f = self.gated(F.Call("COUNT", (counted,)), "Row shown", "Row shown", "integer")
            self.v.filters.append(VisualFilter(f, "true"))

    def place(self, i: Instance) -> str:
        col = self.m.wb.datasources[i.ds].columns.get(i.column) if i.ds in self.m.wb.datasources else None
        return col.geo if col else ""

    def map(self, shelf, enc, marks) -> None:
        """A map on which Tableau finds the places by name."""
        v = self.v
        v.type = "azureMap"
        v.filled = any(t == "geometry" for t, _ in self.ws.encodings) or "Multipolygon" in marks
        if len(shelf) != 2 or any(i.special != "generated" for i in shelf) or len(marks) != 1:
            v.manual("Several maps or map layers on one sheet are not converted yet.")
        if marks - {"Automatic", "Circle", "Shape", "Square", "Multipolygon"}:
            v.manual("This kind of mark on a map is not converted yet.")
        dims = list(dict.fromkeys(i for t in ("lod", "color", "text", "shape", "size") for i in enc.get(t, []) if not self.is_measure(i)))
        places = sorted((i for i in dims if self.place(i) in LEVELS), key=lambda i: LEVELS.index(self.place(i)))
        color = [i for i in enc.get("color", []) if not self.is_measure(i)][:1]
        if any(self.m.wb.datasources[i.ds].columns[i.column].calc_class == "categorical-bin" for i in places):
            v.manual("Territories made by grouping places are not converted yet.")
        if not places:
            v.manual("Tableau worked out the positions on this map, and no field on the sheet names a place Power BI knows.")
        elif [i for i in dims if i not in places + color]:
            v.manual("The marks on this map are split by a field that is not a place.")
        self.add("Category", *places)
        v.roles["Category"] = self.one_label(v.roles["Category"], ", ", "Place")
        self.add("Series", *color)
        if not v.roles["Series"]:
            v.roles.pop("Series")
        for i in color:
            shown = self.m.fields.column(i.ds, i.column).aliases if i.ds in self.m.wb.datasources else {}
            v.colors = {shown.get(k, k): c for k, c in self.ws.colors.get(i.column, {}).items()}
        size = [i for i in enc.get("size", []) if self.is_measure(i)]
        if size and not v.filled:
            self.add("Size", size[0])
        for i in enc.get("color", []):
            if self.is_measure(i):
                self.add("Tooltips", i)
                v.gradient = self.field(i)
                v.gradient_reversed = (self.ws.gradient or {}).get("reverse") == "true"
                v.looks.append("The colour scale is close to Tableau's, not identical.")
        self.add("Tooltips", *[i for t in ("text", "lod", "size") for i in enc.get(t, []) if self.is_measure(i) and (t != "size" or v.filled)])
        v.check("Power BI finds the places on this map by name through Azure Maps, which must be allowed in Power BI. Check that each place is where Tableau showed it.")

    def scatter(self, ys, xs, dims, enc) -> None:
        v = self.v
        v.type = "scatterChart"
        if len(ys) > 1 or len(xs) > 1:
            v.manual("Several axes on one sheet are not converted yet for scatter plots.")
        self.add("X", xs[0])
        self.add("Y", ys[0])
        notes = enc.get("lod", []) + enc.get("text", [])
        detail = dims + [i for i in notes if not self.is_measure(i)]
        if detail:
            self.add("Category", *detail)
            v.roles["Category"] = self.one_label(v.roles["Category"])
        for i in enc.get("lod", []):
            if self.is_measure(i):
                self.add("Tooltips", i)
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

    def one_label(self, fields: list[Field], join: str = " | ", category: str | None = None) -> list[Field]:
        """A dot can carry one label in Power BI, so join several into one."""
        if len(fields) < 2:
            return fields
        forms = {"string": "{0}", "integer": '({0} & "")', "date": 'FORMAT({0}, "yyyy-mm-dd")'}
        if len({f.table for f in fields}) > 1 or any(f.kind not in forms for f in fields):
            self.v.manual("Its dots are split by several fields that cannot be joined into one label.")
            return fields[:1]
        table = fields[0].table
        key = ("label", join, table, tuple(f.name for f in fields))
        if key not in self.m.by_key:
            self.m.by_key[key] = self.m.names.new_column(table, join.join(f.label for f in fields))
            self.m.add_column(table, self.m.by_key[key], f' & "{join}" & '.join(forms[f.kind].format(f.ref) for f in fields), "string", category=category)
        sql = f" || '{join}' || ".join(f"coalesce(cast({f.sql} as text), '')" for f in fields) if all(f.sql for f in fields) else None
        return [Field(table, self.m.by_key[key], False, join.join(f.label for f in fields), "string", "", sql, fields[0].homes)]

    def chart(self, measures, dims, other, enc, vertical, marks) -> None:
        v = self.v
        ticks = "GanttBar" in marks and not enc.get("size")  # without a size, a Gantt bar is a thin line at the value
        color = [i for i in enc.get("color", []) if not self.is_measure(i)]
        series = color[:1]
        headings = [i for i in dims + other if self.is_measure(i)]
        if headings:  # a number written as a heading, such as a rank
            dims, other = ([i for i in x if i not in headings] for x in (dims, other))
            self.add("Tooltips", *headings)
            v.looks.append("A number written beside the axis is in the tooltip instead.")
        if len(color) < len(enc.get("color", [])):
            v.looks.append(BAR_COLOURS)
        placed = {(i.column, i.derivation) for i in dims + other + series}
        split = [i for t in ("lod", "text", "shape", "size", "color") for i in enc.get(t, [])
                 if not self.is_measure(i) and (i.column, i.derivation) not in placed]
        same = [i for i in split if self.has_one_value(i)]
        if same:
            split = [i for i in split if i not in same]
            v.looks.append(f"The text of [{self.m.fields.column(same[0].ds, same[0].column).caption}] beside the marks is not shown.")
        adds = all(m.derivation in ("Sum", "Count") for m in measures) and marks <= {"Automatic", "Bar", "Area"}
        if split:
            note = "Tableau splits these marks by another field, which is left out here."
            if adds:
                v.check(note + " The totals are the same.")
            else:
                v.manual(note)
        category = [i for i in dims if (i.column, i.derivation) not in {(c.column, c.derivation) for c in series}]
        if series and marks != {"Pie"}:  # a second pie is the hole of a ring
            if series[0] in self.ws.uneven and series[0] not in dims + other and not adds:
                v.manual("Tableau splits only some of its marks by colour, and Power BI would split all of them.")
            if len(set(measures)) > 1 and series[0] in other:
                series = []  # the small multiples already split it
                v.looks.append("The parts of this chart are not coloured differently.")
            elif len(set(measures)) > 1 and not other and series[0] not in dims:
                other, series = series, []  # a Power BI chart with a legend takes only one number
                v.looks.append("Tableau splits this chart by colour. Power BI shows one small chart for each.")
            elif len(set(measures)) > 1:
                v.manual("It shows several numbers, each split by colour. A Power BI chart can split only one.")
                series = []
        nested = len(category) < len(dims)  # the colour is also an axis level: side by side bars
        dated = any(i.derivation in DATE_PARTS or i.derivation in DATE_TRUNCS or
                    self.m.fields.type(i.ds, F.Ref(i.column)) in ("date", "datetime") for i in category)
        mark = next(iter(marks - {"Automatic"}), "Automatic") if len(marks) == 1 else "Automatic"
        distinct = list(dict.fromkeys(measures))
        line = None if ticks or series or not vertical or not category else self.line_over_bars(distinct, dated)
        if line:
            distinct.remove(line)
            marks = {"Bar"}
            mark = "Bar"
        if ticks:
            marks.discard("GanttBar")
            if not marks:
                mark = "Circle"
                v.looks.append("Tableau draws thin lines here. They are dots in Power BI.")
            elif marks <= {"Bar", "Automatic"}:
                mark = "Bar"
                v.looks.append("The line at the end of each bar is not drawn." if len(distinct) == 1 else
                               "The thin line that marks a second number is a bar of its own.")
        if len(distinct) > 1 and not any(i.special == "measure_values" for i in self.ws.rows + self.ws.cols):
            if not (self.ws.same_scale and len(distinct) == 2):  # synchronized axes are one axis already
                v.check("Tableau draws these measures on separate axes. They share one axis here.")
        if len(marks) > 1 and marks <= {"Automatic", "Line", "Circle", "Shape"} and len(distinct) == 1:
            v.markers = True  # a line with dots drawn over it
        elif len(marks) > 1:
            v.check("Tableau mixes chart types on this sheet. One type is used here.")
        if other:
            v.check("Tableau repeats this chart for each value of a field. Small multiples hold it here.")
        if mark == "Pie":
            v.type = "pieChart"
            slices = enc.get("wedge-size") or []
            self.add("Category", *(series or category))
            self.add("Y", *(slices or distinct))
            if not slices:
                v.manual("The numbers behind the slices of this pie could not be read.")
            elif len(slices) > 1 and (series or category):
                v.manual("This pie shows several numbers, each split by a field. A Power BI pie can hold only one.")
            elif not (series or category):
                v.type = "hundredPercentStackedBarChart"
                v.looks.append("This pie has a slice for each number. Here it is one bar, divided in the same way.")
                homes = frozenset().union(*(f.homes for f in map(self.field, slices) if f))
                if len(homes) > 1:
                    v.manual("It compares totals of several related tables with no category.")
                table = self.m.names.table(self.ds, next(iter(homes), ""))
                v.roles["Category"] = [Field(table, self.m.single_column(table), False, "All", sql="'All'", homes=homes)]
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
        if line:
            v.type, v.second_axis = "lineClusteredColumnComboChart", not self.ws.same_scale
        if category:
            self.add("Category", *category)
        elif self.v.status != "manual":
            # Only measures side by side. Power BI charts still need a category.
            homes = frozenset().union(*(f.homes for f in map(self.field, distinct) if f))
            if len(homes) > 1:
                v.manual("It compares totals of several related tables with no category.")
            table = self.m.names.table(self.ds, next(iter(homes), ""))
            v.roles["Category"] = [Field(table, self.m.single_column(table), False, "All", sql="'All'", homes=homes)]
            v.hide_category = True
        self.add("Y", *distinct)
        if line:
            self.add("Y2", line)
        if series:
            self.add("Series", *series)
            known = self.m.wb.datasources[series[0].ds].columns if series[0].ds in self.m.wb.datasources else {}
            shown = known[series[0].column].aliases if series[0].column in known else {}
            v.colors = {shown.get(k, k): c for k, c in self.ws.colors.get(series[0].column, {}).items()}
        if other:
            self.add("Rows", *other)

    def line_over_bars(self, measures, dated: bool) -> Instance | None:
        """The number drawn as a line, on a sheet with one number as bars and one as a line."""
        kinds = {i: {"Automatic": "Line" if dated else "Bar"}.get(m, m) for i, m in self.ws.axis_marks}
        if len(measures) != 2 or len(self.ws.axis_marks) != 2 or sorted(kinds.get(m, "") for m in measures) != ["Bar", "Line"]:
            return None
        return next(m for m in measures if kinds[m] == "Line")

    def lines(self) -> None:
        """Reference lines. A line that cannot be right is left out and named: the chart itself is not wrong without it."""
        v = self.v
        if v.status == "manual":
            return
        for r in self.ws.ref_lines:
            try:
                v.ref_lines.append(self.line(r))
            except Unsupported as e:
                v.check(f"A reference line is missing: {e}.")

    def line(self, r: dict) -> RefLine:
        v, how = self.v, r.get("formula", "")
        if set(r) - LINE_PARTS:
            raise Unsupported("it is a band, a distribution or has an option there is no rule for")
        shown = {n: i for i, n in self.ws.names.items()}
        axis = shown.get(bare("[" + r.get("axis-column", "").rsplit("].[", 1)[-1]))
        if axis is None or not self.is_measure(axis):
            raise Unsupported("it does not stand on the axis of a number")
        f = self.field(axis)
        roles = {"scatterChart": ("X", "Y")}.get(v.type, ("Y",) if v.type.endswith(("BarChart", "barChart", "ColumnChart", "columnChart", "lineChart", "AreaChart", "ComboChart")) else ())
        if f.ref in [g.ref for g in v.roles.get("Y2", [])]:
            if v.second_axis:
                raise Unsupported("it stands on the second scale, and Power BI only draws them on the first")
            roles = ("Y2",)
        role = next((x for x in roles if f.ref in [g.ref for g in v.roles.get(x, [])]), None)
        if role is None or v.type.startswith("hundred"):
            raise Unsupported("this chart has no axis for it")
        upright = role == "X" or v.type in ("barChart", "clusteredBarChart")
        label = r.get("label") or ""
        text = re.sub(r"\s*<[^>]*>\s*", " ", label).strip(" :=") or f.label
        kind = r.get("label-type", "none")
        show = {"none": "", "automatic": "Value", "custom": "ValueAndName" if "<Value>" in label else "Name"}.get(kind, "Name")
        if how == "constant":
            try:
                return RefLine(upright, float(r["value"]), text, show)
            except (KeyError, ValueError):
                raise Unsupported("its value is not a number")
        text = text if label else f"{how.capitalize()} {f.label}"
        if how not in LINES:
            raise Unsupported(f"there is no rule for '{how}'")
        if r.get("value-column") != r.get("axis-column"):
            raise Unsupported("it is worked out from another number than the one on its axis")
        dims = [d for d in v.fields() if not d.measure]
        panes = len(v.roles.get("Category", [])) > 1 or v.roles.get("Rows")
        if r.get("scope") != "per-table" and (r.get("scope") != "per-pane" or panes):
            raise Unsupported("Tableau draws one for each part of the chart, and Power BI only one for all")
        if f.calc or self.calc_keeps or self.keeps or self.joins:
            raise Unsupported("it is worked out from a table calculation, a blend or a sheet filtered by a total")
        if any(isinstance(g, OnAxis) for g in self.gates) or any(d.table != f.table for d in dims):
            raise Unsupported("its marks are split by a field of another table")
        rows = f"SUMMARIZE({quote_table(f.table)}, {', '.join(d.ref for d in dims)})" if dims else "{1}"
        dax, sql = LINES[how]
        key = ("line", self.ds, how, f.ref, tuple(d.ref for d in dims))
        if key not in self.m.by_key:
            self.m.add_measure(self.ds, key, f"{how.capitalize()} line of {f.name}", f"{dax}({rows}, {f.ref})", self.m.formats.get(f.name), f.table)
        return RefLine(upright, Field(f.table, self.m.by_key[key], True, text, "real"), text, show, how, f, sql)

    def sort(self) -> None:
        """Sort the visual as Tableau does. Left to itself, Power BI puts the largest bar first."""
        v = self.v
        if v.status == "manual" or v.type in ("scatterChart", "azureMap"):
            return
        table = v.type in ("tableEx", "pivotTable")
        dims = v.roles.get("Rows" if v.type == "pivotTable" else "Category", []) if v.type != "tableEx" else [f for f in v.fields() if not f.measure]
        dims = [d for d in dims if d.column]
        v.order = [(d, "Ascending") for d in dims]
        kinds = {i: [k for j, k, _ in self.ws.sorts if j == i] for i, _, _ in self.ws.sorts if i.ds == self.ds}
        shown = [i for i in kinds if any(f.column == i.column and not f.measure for f in v.fields())]
        first = [i for i in shown if len(dims) == 1 and i.column == dims[0].column and len(kinds[i]) == 1]
        for i in first:
            by = self.sort_field(i, dims[0], kinds[i][0], table)
            if by:
                v.order = [by]
                shown.remove(i)
        shown = [i for i in shown if not (kinds[i] == ["manual-sort"] and any(f.place and f.column == i.column for f in v.fields()))]
        if shown:
            v.looks.append("The values of a field have an order of their own in Tableau. They are in alphabetical order here.")
        elif any(self.m.fields.column(self.ds, d.column).sorted for d in dims) and v.order == [(d, "Ascending") for d in dims]:
            v.looks.append("A field has a default order in Tableau. Its values are in alphabetical order here.")

    def sort_field(self, i: Instance, d: Field, kind: str, table: bool) -> tuple[Field, str] | None:
        """What to sort by, and the direction. A number that only sorts is added to the tooltip of a chart."""
        v = self.v
        if kind == "natural-sort":
            return d, "Descending" if next(x for j, _, x in self.ws.sorts if j == i) == "DESC" else "Ascending"
        try:
            total = self.by_total(d)
            if not total:
                return None
            f, way = total[0], "Descending" if total[1] else "Ascending"
        except (Unsupported, F.FormulaError):
            return None
        there = [x for x in v.fields() if x.measure]
        if f.ref in [x.ref for x in there]:
            return f, way
        # Another number may add rows to the visual, unless it counts the same rows as the numbers there.
        if table or not there or any(x.homes != f.homes for x in there) or not (f.sql or f.once) or any(isinstance(g, OnAxis) for g in self.gates):
            return None
        v.roles.setdefault("Tooltips", []).append(f)
        return f, way

    def tooltips(self, enc) -> None:
        if self.v.type in ("tableEx", "pivotTable"):
            return
        shown = [f.ref for f in self.v.fields()]
        labels = [f for f in (self.field(i) for i in enc.get("text", []) if self.is_measure(i)) if f and f.ref not in shown]
        if labels and self.v.type != "scatterChart":
            self.v.looks.append("The number written on the chart is in the tooltip instead.")
        if self.v.type.endswith(("BarChart", "barChart", "ColumnChart", "columnChart", "ComboChart", "lineChart", "AreaChart", "areaChart")) and not labels and self.ws.labels:
            numbers = [f.ref for role in ("Y", "Y2") for f in self.v.roles.get(role, [])]
            text = [i for i in enc.get("text", []) if i.special != "measure_values"]
            if self.ws.labels == "some":
                self.v.looks.append("Tableau writes the numbers on some marks only, such as the largest. They are not written here.")
            elif all(self.is_measure(i) and (f := self.field(i)) and f.ref in numbers for i in text):
                self.v.labels = True  # without a field on Label, Tableau writes the number of the axis
            else:
                self.v.looks.append("The text written on the marks is not shown.")
        self.add("Tooltips", *labels, *[i for i in enc.get("tooltip", []) if self.is_measure(i)])
        if not self.v.roles.get("Tooltips"):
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
            p = self.m.wb.parameters.get(r.field.column) if r.field.ds == "Parameters" else None
            if p and (p.labels or p.datatype in ("string", "integer")):
                node = self.param_shown(p)
                parts.append(node if p.labels or p.datatype == "string" else F.Call("STR", (node,)))
                continue
            if r.field.special or r.field.ds != self.ds:
                v.check("Part of the title comes from a field that is not converted.")
                continue
            node = self.tree(r.field)
            if r.field.derivation == "None":
                node = F.Call("ATTR", (node,))
            parts.append(F.Call("IFNULL", (F.Call("STR", (node,)), F.Lit("", "string"))))
        try:
            for p in parts:
                if not self.m.fields.blends(self.ds, p) and self.m.blocked(self.ds, p):
                    raise Unsupported(f"it uses [{self.m.blocked(self.ds, p)}], which was not converted")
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

    # ---- related tables ----------------------------------------------------------------

    def across_tables(self) -> None:
        """Refuse a sheet that would lose rows without a match in Power BI."""
        if not self.many or self.v.status == "manual":
            return
        fields = self.v.fields()
        dims = frozenset().union(*(f.homes for f in fields if not f.measure))
        by = dims | {h for h, no_blanks in self.filter_homes if not no_blanks}
        measured = frozenset().union(*(f.homes for f in fields + self.keeps if f.measure))
        ks = self.m.links.get(self.ds, [])
        try:
            bad = [(m, b) for m in measured for b in by if not links.keeps_rows(ks, m, b)]
        except Unsupported as e:
            self.v.manual(f"Not converted: {e}.")
            return
        names = self.m.wb.datasources[self.ds].related
        for m, b in bad:
            self.v.manual(f"Some rows of {names[m].caption} have no match in {names[b].caption}. Tableau shows them as Null and Power BI would leave them out.")

    def related_sql(self, fields) -> str:
        """Expected numbers over related tables.

        Each measure is worked out on its own table. Other tables only add
        labels and filters, and repeated matches are removed before totalling.
        """
        ks = self.m.links.get(self.ds, [])
        dims = [(n, f) for n, f in enumerate(fields) if not f.measure]
        needed = frozenset().union(*(f.homes for _, f in dims)) | {h for h, _ in self.filter_homes}
        where = f" WHERE {' AND '.join(self.where)}" if self.where else ""
        if not self.many and self.joins:
            raise Unsupported("there is no expected-value rule for level-of-detail totals in a blend")

        def table(home):
            return f"{{table:{home}}}"
        cols = ", ".join(f"{f.sql} AS c{n}" for n, f in dims)
        parts = {}
        for n, f in enumerate(fields):
            if f.measure:
                if len(f.homes) != 1:
                    raise Unsupported("one number reads several related tables, and there is no expected-value rule for that yet")
                parts.setdefault((next(iter(f.homes)), n if f.once else None), []).append((n, f))
        if not parts:
            start = min(needed)
            return (f"SELECT DISTINCT {cols} FROM "
                    f"{links.joined(ks, table, start, sorted(needed), f'{table(start)} AS {quote(start)}', 'INNER')}{where}"
                    f" ORDER BY {', '.join(str(i + 1) for i in range(len(dims)))}")
        queries = []

        def dim(sql):
            n = next((n for n, f in dims if f.sql == sql), None)
            if n is None:
                raise Unsupported("there is no expected-value rule for the way this blend shows its linking field")
            return n
        for (home, single), measures in parts.items():
            q = quote(home or "t")
            first = f"(SELECT row_number() over () AS __row, * FROM {table(home)}) AS {q}"
            if not self.many:
                first, needed = f"(SELECT row_number() over () AS __row, * FROM {{table:}}) AS {q}", ()
            inner = (f"SELECT DISTINCT {q}.*{', ' + cols if cols else ''} FROM "
                     f"{links.joined(ks, table, home, sorted(needed), first, 'LEFT')}{where}")
            keys = "".join(f"{q}.c{n} AS c{n}, " for n, _ in dims)
            group = f" GROUP BY {', '.join(f'{q}.c{n}' for n, _ in dims)}" if dims else ""
            if single is not None:
                marks, value, total = measures[0][1].once
                keyed = "".join(f", {k} AS k{x}" for x, k in enumerate(marks))
                each = f"SELECT DISTINCT {keys}{value} AS v{keyed} FROM ({inner}) AS {q}"
                by = f" GROUP BY {', '.join(f'o.c{n}' for n, _ in dims)}" if dims else ""
                queries.append((f"(SELECT {''.join(f'o.c{n}, ' for n, _ in dims)}{total} AS c{single} FROM ({each}) AS o{by})", [single]))
                continue
            for k in sorted({int(k) for _, f in measures for k in re.findall('"__lod([0-9]+)"', f.sql)}):  # results of INCLUDE and EXCLUDE
                how, by, (value,) = self.lods[k]
                by = [self.after(x) for x in by]
                part = [f"{q}.c{n}" for n, f in dims if how == "INCLUDE" or f.sql not in by] + (by if how == "INCLUDE" else [])
                on = " AND ".join(f"{x} IS NOT DISTINCT FROM l.k{j}" for j, x in enumerate(part)) or "TRUE"
                each = (f"SELECT {''.join(f'{x} AS k{j}, ' for j, x in enumerate(part))}{self.after(value)} AS v FROM ({inner}) AS {q}"
                        + (f" GROUP BY {', '.join(part)}" if part else ""))
                inner = f'SELECT {q}.*, l.v AS "__lod{k}" FROM ({inner}) AS {q} JOIN ({each}) AS l ON {on}'
            firsts = ""
            for k in sorted({int(k) for _, f in measures for k in re.findall('"__once([0-9]+)"', f.sql)}):  # one row for each FIXED result of a mark
                part = [f"{q}.c{n}" for n, _ in dims] + [self.after(x) for x in self.onces[k]]
                firsts += f", row_number() over ({'PARTITION BY ' + ', '.join(part) if part else ''}) AS \"__once{k}\""
            if firsts:
                inner = f"SELECT *{firsts} FROM ({inner}) AS {q}"
            queries.append((f"(SELECT {keys}{', '.join(f'{f.sql} AS c{n}' for n, f in measures)} FROM ({inner}) AS {q}{self.blend_joins(lambda k: f'{q}.c{dim(k)}')}{group})",
                            [n for n, _ in measures]))
        out, have = f"{queries[0][0]} AS p0", dict.fromkeys(queries[0][1], "p0")
        key = {n: f"p0.c{n}" for n, _ in dims}
        for i, (q, ns) in enumerate(queries[1:], 1):
            on = " AND ".join(f"{key[n]} IS NOT DISTINCT FROM p{i}.c{n}" for n in key) or "TRUE"
            out += f" FULL OUTER JOIN {q} AS p{i} ON {on}"
            key = {n: f"coalesce({k}, p{i}.c{n})" for n, k in key.items()}
            have.update(dict.fromkeys(ns, f"p{i}"))
        order = f" ORDER BY {', '.join(str(n + 1) for n in key)}" if key else ""
        shown = {**{n: f"{p}.c{n}" for n, p in have.items()}, **key}
        return f"SELECT {', '.join(f'{shown[n]} AS c{n}' for n in range(len(fields)))} FROM {out}{order}"

    # ---- expected numbers --------------------------------------------------------------

    def after_context(self) -> None:
        """Tableau applies context filters before FIXED formulas, and the DAX works those out over all rows.

        So the numbers are worked out both ways, and the sheet is converted again when they differ. Then its
        measures apply the context filters themselves, and only its categories are left to test.
        """
        v = self.v
        if not self.context or v.status == "manual":
            return
        if v.sql is None:
            shown = self.ws.rows + self.ws.cols + [e for _, e in self.ws.encodings] + [f.field for f in self.ws.filters if not f.context]
            if self.late:
                shown = [i for i in self.ws.rows + self.ws.cols + [e for _, e in self.ws.encodings] if not self.is_measure(i)]
            if any(isinstance(n, F.Lod) for i in shown if i.ds == self.ds and not i.special for n in self.whole(F.Ref(i.column))):
                v.manual("Tableau applies its context filter before a FIXED formula, and whether that changes the numbers could not be tested.")
                v.late = not self.late
            return
        homes = set(re.findall(r"\{fixed:([^}]*)\}", v.sql))
        if not homes:
            return
        if any(h != home for h, _ in self.context for home in homes):
            v.manual("Its context filter and its FIXED formula are on different related tables, and Tableau applies the filter first.")
            return
        tests = [test for _, test in self.context]
        v.context_sql = v.sql
        for home in homes:
            v.context_sql = v.context_sql.replace(f"{{fixed:{home}}}", self.passing(home, tests))

    def expected(self) -> None:
        v = self.v
        fields = v.fields()
        keeps, calcs = self.keeps, fields + [k for k, _ in self.calc_keeps]
        if keeps and any(f.calc for f in calcs):
            v.manual("It filters on a total and shows a table calculation. Tableau filters first, and that has no rule yet.")
        if v.status == "manual" or not fields:
            v.sql_problem = v.sql_problem or "the sheet is not fully converted"
            return
        if any(f.sql is None and not f.once for f in calcs + keeps) or None in self.where:
            v.sql_problem = v.sql_problem or "part of it has no expected-value rule"
            return
        if self.joins and any(f.calc for f in calcs):
            v.sql_problem = "there is no expected-value rule for a table calculation in a blend"
            return
        if any(f.calc for f in calcs) and any(f.once or '"__once' in (f.sql or "") or '"__lod' in (f.sql or "") for f in calcs):
            v.sql_problem = "there is no expected-value rule for a table calculation beside a total of FIXED results"
            return
        if any(f.calc for f in calcs):
            v.sql = self.calc_sql(calcs)
            self.unique_ranks(v.sql, calcs)
            if self.calc_keeps:  # last, as in Tableau: the calculations have seen every row
                t = ToSql(self.m.fields, self.ds, self.params)
                tests = [t.sql(condition(F.Given("", f"c{n}", k.kind), f, k.kind)) for n, (k, f) in enumerate(self.calc_keeps, len(fields))]
                v.sql = f"SELECT {', '.join(f'c{n}' for n in range(len(fields)))} FROM ({v.sql}) AS s WHERE {' AND '.join(tests)}"
            return
        every = fields + keeps
        if self.many or any(f.once or '"__once' in f.sql or '"__lod' in f.sql for f in every):
            try:
                sql = self.related_sql(every)
            except Unsupported as e:
                v.sql_problem = str(e)
                return
        else:
            select = ", ".join(f"{f.sql} AS c{n}" for n, f in enumerate(every))
            groups = [str(n + 1) for n, f in enumerate(every) if not f.measure]
            where = f" WHERE {' AND '.join(self.where)}" if self.where else ""
            group = f" GROUP BY {', '.join(groups)} ORDER BY {', '.join(groups)}" if groups else ""
            sql = f"SELECT {select} FROM {{table:}}{self.blend_joins()}{where}{group}"
        if keeps:
            columns = ", ".join(f"c{n}" for n in range(len(fields)))
            sql = f"SELECT {columns} FROM ({sql}) AS s WHERE {' AND '.join(f'c{n} = 1' for n in range(len(fields), len(every)))}"
        v.sql = sql

    def calc_sql(self, fields) -> str:
        """Expected numbers for table calculations, worked out after the sheet's own totals."""
        where = f" WHERE {' AND '.join(self.where)}" if self.where else ""

        def totals(dims, measures):
            cols = [f"{f.sql} AS c{n}" for n, f in dims + measures if not (f.calc and f.calc[0] == "Composed")]
            cols += [f"{b.sql} AS x{n}_{k}" for n, f in measures if f.calc and f.calc[0] == "Composed" for k, b in enumerate(f.calc[4])]
            cols += [f"{t[0].sql} AS s{n}" for n, f in dims if measures and f.kind == "string" and (t := self.by_total(f)) and t[0].sql]
            by = f" GROUP BY {', '.join(str(k + 1) for k in range(len(dims)))}" if dims else ""
            return f"(SELECT {', '.join(cols)} FROM {self.calc_source()}{where}{by})"
        dims = [(n, f) for n, f in enumerate(fields) if not f.measure]
        source = totals(dims, [(n, f) for n, f in enumerate(fields) if f.measure]) + " AS b"
        composed = {}
        for n, f in enumerate(fields):  # before any join: each step is a layer around the totals
            if f.calc and f.calc[0] == "Composed":
                part = [k for k, d in dims if d.ref in f.calc[2]]
                order = next((k for k, d in dims if d.ref in f.calc[1]), 0)
                words = (f"PARTITION BY {', '.join(f'b.c{k}' for k in part)}" if part else "",
                         f"ORDER BY {self.place_sql(fields[order], f'b.c{order}', f'b.s{order}')}", f"x{n}_", f"y{n}_")
                for k, sql in enumerate(f.calc[5]):
                    source = f"(SELECT b.*, {fill(sql, *words)} AS y{n}_{k} FROM {source}) AS b"
                composed[n] = fill(f.sql, *words)
        out = []
        for n, f in enumerate(fields):
            value = f"b.c{n}"
            if f.calc:
                kind, along, rest, c = f.calc[:4]
                part = [(k, d) for k, d in dims if d.ref in rest]
                if kind == "Composed":
                    value = composed[n]
                elif kind == "PctTotal":
                    on = " AND ".join(f"b.c{k} IS NOT DISTINCT FROM t{n}.c{k}" for k, _ in part) or "TRUE"
                    source += f" LEFT JOIN {totals(part, [(n, f)])} AS t{n} ON {on}"
                    value = f"cast({value} as double precision) / nullif(t{n}.c{n}, 0)"
                else:
                    restart = f"PARTITION BY {', '.join(f'b.c{k}' for k, _ in part)} " if part else ""
                    order = next(k for k, d in dims if d.ref in along)
                    over = f"{restart}ORDER BY {self.place_sql(fields[order], f'b.c{order}', f'b.s{order}')} NULLS FIRST"
                    if kind in ("CumTotal", "CumPct"):
                        share = f" / nullif(cast(sum({value}) OVER ({restart}) as double precision), 0)" if kind == "CumPct" else ""
                        value = f"CASE WHEN {value} IS NOT NULL THEN sum({value}) OVER ({over} ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW){share} END"
                    elif kind == "WindowTotal":
                        a, z = c.window
                        rows = f"OVER ({over} ROWS BETWEEN {-a} PRECEDING AND {z} FOLLOWING)"
                        value = f"{c.fn.lower()}(cast({value} as double precision)) {rows}"
                        if c.whole:
                            value = f"CASE WHEN count(*) {rows} = {z - a + 1} THEN {value} END"
                    elif kind in ("Difference", "PctDiff"):
                        then = f"lag({value}, {-c.window[0]}) OVER ({over})"
                        value = f"({value} - {then})"
                        if kind == "PctDiff":
                            value = f"(cast({value} as double precision) / nullif(abs({then}), 0))"
                    else:
                        value = rank_sql(*c.rank.split(","), value, restart)
            out.append(f"{value} AS c{n}")
        order = f" ORDER BY {', '.join(str(n + 1) for n, _ in dims)}" if dims else ""
        return f"SELECT {', '.join(out)} FROM {source}{order}"

    def check_query(self, v: Visual) -> str:
        """A DAX query that returns the same table from Power BI."""
        args = [f.ref for f in v.fields() if not f.measure]
        args += [self.m.param_filter(p, value) for p, value in self.params.items()]
        for f in v.filters:
            if f.kind in ("true", "total"):
                continue  # added below as a column: rows where it is blank drop out
            t = ToDax(self.m.fields, self.m.names, self.ds, inline=True)
            node = condition(F.Ref("x"), f, f.field.kind)
            args.append(f"FILTER(ALL({f.field.ref}), {self.column_test(t, node, f)})")
        args += [f'"{x.label.strip() or "Text"} {n}", {x.ref}' for n, x in enumerate(v.fields()) if x.measure]
        shown = [f.field.ref for f in v.filters if f.kind in ("true", "total")]
        if shown:
            args.append('"(row shown)", ' + (shown[0] if len(shown) == 1 else f"IF({' && '.join(f'{x} >= 1' for x in shown)}, 1)"))
        places = [quote_table(f.table) + quote_column(f.place) for f in v.fields() if f.place]
        if not places:
            return "EVALUATE\nSUMMARIZECOLUMNS(\n    " + ",\n    ".join(args) + "\n)\n"
        # Power BI groups by the hidden columns too, so the check does the same and then leaves them out.
        names = [f.ref for f in v.fields() if not f.measure]
        names += [quote_column(a[1:a.index('", ')]) for a in args if a.startswith('"')]
        picked = ",\n    ".join(f"\"{n} {x.replace(chr(34), chr(34) * 2)}\", {x}" for n, x in enumerate(names))
        return "EVALUATE\nSELECTCOLUMNS(SUMMARIZECOLUMNS(\n    " + ",\n    ".join(places + args) + f"\n),\n    {picked}\n)\n"

    def column_test(self, t: ToDax, node, f: VisualFilter) -> str:
        t.value_ref, t.here = f.field.ref, ""  # the shown field stands for itself
        t.ref = lambda n, agg: f.field.ref
        t.type = lambda n: f.field.kind if isinstance(n, F.Ref) else self.m.fields.type(self.ds, n)
        return t.truth(node, False)


def fill(sql: str, part: str, order: str, total: str, step: str) -> str:
    """Put real columns into the SQL of a table calculation. total and step: how their columns are named."""
    sql = sql.replace("{part}", part).replace("{order}", order)
    return re.sub(r"\{([bs])(\d+)\}", lambda m: f"b.{total if m.group(1) == 'b' else step}{m.group(2)}", sql)


def rank_sql(style: str, direction: str, value: str, restart: str) -> str:
    over = f"OVER ({restart}ORDER BY {value} {'DESC' if direction == 'Descending' else 'ASC'} NULLS LAST"
    place = {"Dense": f"dense_rank() {over})", "ModifiedCompetition": f"count({value}) {over} RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)"}.get(style, f"rank() {over})")
    return f"CASE WHEN {value} IS NOT NULL THEN {place} END"


def period_ends(p) -> tuple:
    """The first moment a relative date filter keeps, and the first moment after it."""
    day = F.parse(f"#{p.anchor}#") if p.anchor else F.Call("TODAY", ())

    def add(part, n, d):
        return F.Call("DATEADD", (F.Lit(part, "string"), F.Lit(n, "integer"), d))
    start = F.Call("DATETRUNC", (F.Lit(p.part, "string"), day))
    return add(p.part, p.first, start), add(p.part, p.last + 1, start) if p.whole or p.last < 0 else add("day", 1, day)


def fixed_days(p) -> tuple[date, date]:
    """First and last day of whole periods around a fixed day."""
    day = date.fromisoformat(p.anchor)

    def start(n: int) -> date:
        if p.part == "day":
            return day + timedelta(days=n)
        size = {"year": 12, "quarter": 3, "month": 1}[p.part]
        months = (day.year * 12 + day.month - 1) // size * size + n * size
        return date(months // 12, months % 12 + 1, 1)
    return start(p.first), start(p.last + 1) - timedelta(days=1) if p.whole or p.last < 0 else day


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
    if f.kind == "relative":
        low, end = period_ends(f.period)
        test = F.Bin("AND", F.Bin(">=", node, low), F.Bin("<", node, end))
        return F.Bin("OR", test, F.Call("ISNULL", (node,))) if f.period.null else test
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
    if f.kind == "notrange":
        if kind not in ("integer", "real", "date", "datetime"):
            raise Unsupported("a filter that leaves out a range of text, because the order can differ")
        return F.Bin("OR", F.Un("NOT", condition(node, replace(f, kind="range"), kind)), null)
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
