"""Translate a parsed Tableau formula into DAX.

The two languages disagree in ways that silently change numbers, so each is
handled on purpose:

* Null. In Tableau, null + 1 is null and null < 5 is not true. In DAX, BLANK
  counts as 0 or "". Every operand that can be null is guarded.
* Three-valued logic. truth(x) builds DAX that is TRUE only when x is
  definitely true (or, negated, definitely false).
* Text. Tableau compares text exactly on extracts; DAX ignores case. EXACT and
  CONTAINSSTRINGEXACT are used.
"""

from __future__ import annotations

from contextlib import contextmanager

from . import formula as F
from .fields import Fields


class Unsupported(Exception):
    """No rule converts this. The message says what and why."""


def quote_table(t: str) -> str:
    return "'" + t.replace("'", "''") + "'"


def quote_column(c: str) -> str:
    return "[" + c.replace("]", "]]") + "]"


def text(value: str) -> str:
    parts = value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = [f'"{p.replace(chr(34), chr(34) * 2)}"' if p else None for p in parts]
    pieces = []
    for i, p in enumerate(out):
        if i:
            pieces.append("UNICHAR(10)")
        if p:
            pieces.append(p)
    if not pieces:
        return '""'
    return pieces[0] if len(pieces) == 1 else "(" + " & ".join(pieces) + ")"


SUNDAY = "The workbook does not say on which day its weeks start. Sunday is assumed, as in the United States."
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
COMPARE = {"=": "==", "!=": "<>", "<": "<", "<=": "<=", ">": ">", ">=": ">="}
OPPOSITE = {"=": "!=", "!=": "=", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}
PARTS = {"year": "YEAR({0})", "quarter": "QUARTER({0})", "month": "MONTH({0})", "day": "DAY({0})",
         "hour": "HOUR({0})", "minute": "MINUTE({0})", "second": "SECOND({0})",
         "weekday": "WEEKDAY({0})", "week": "WEEKNUM({0}, %d)", "dayofyear": "(INT({0}) - INT(DATE(YEAR({0}), 1, 1)) + 1)"}
TRUNC = {"year": "DATE(YEAR({0}), 1, 1)", "quarter": "DATE(YEAR({0}), QUARTER({0}) * 3 - 2, 1)",
         "month": "DATE(YEAR({0}), MONTH({0}), 1)", "day": "DATE(YEAR({0}), MONTH({0}), DAY({0}))",
         "week": "(DATE(YEAR({0}), MONTH({0}), DAY({0})) - WEEKDAY({0}, %d) + 1)"}
# Null in any argument gives null, in both languages once guarded.
SIMPLE = {
    "ABS": "ABS({0})", "SQRT": "SQRT({0})", "SQUARE": "POWER({0}, 2)", "POWER": "POWER({0}, {1})",
    "EXP": "EXP({0})", "LN": "LN({0})", "SIGN": "SIGN({0})", "PI": "PI()", "SIN": "SIN({0})",
    "COS": "COS({0})", "TAN": "TAN({0})", "ASIN": "ASIN({0})", "ACOS": "ACOS({0})",
    "ATAN": "ATAN({0})", "RADIANS": "RADIANS({0})", "DEGREES": "DEGREES({0})",
    "CEILING": "(-INT(-({0})))", "FLOOR": "INT({0})", "INT": "TRUNC({0})", "DIV": "TRUNC(DIVIDE({0}, {1}))",
    "LEN": "LEN({0})", "UPPER": "UPPER({0})", "LOWER": "LOWER({0})",
    "LEFT": "LEFT({0}, {1})", "RIGHT": "RIGHT({0}, {1})", "REPLACE": "SUBSTITUTE({0}, {1}, {2})",
    "ASCII": "UNICODE({0})", "CHAR": "UNICHAR({0})", "SPACE": 'REPT(" ", {0})',
    "YEAR": "YEAR({0})", "MONTH": "MONTH({0})", "DAY": "DAY({0})", "QUARTER": "QUARTER({0})",
    "MAKEDATE": "DATE({0}, {1}, {2})",
}
AGG = {"SUM": "SUM", "AVG": "AVERAGE", "MIN": "MIN", "MAX": "MAX", "MEDIAN": "MEDIAN",
       "STDEV": "STDEV.S", "STDEVP": "STDEV.P", "VAR": "VAR.S", "VARP": "VAR.P", "COUNT": "COUNTA"}


# Totals that change when a value is repeated.
ONCE = {"SUM", "AVG", "COUNT", "MEDIAN", "PERCENTILE", "STDEV", "STDEVP", "VAR", "VARP"}


# The usual pattern that writes 1234567 as 1,234,567. Other patterns have no rule.
THOUSANDS = r"\d{1,3}(?=(\d{3})+(?!\d))"


class ToDax:
    """One translation. Collects notes and the parameters it used."""

    def __init__(self, fields: Fields, names, ds: str, inline: bool = False, context: tuple = ()):
        """inline: the result goes into a measure, where filters of the sheet are active.

        context: the sheet's context filters, if FIXED formulas must be worked out after them.
        """
        self.inline, self.context = inline, context
        self.many = len(fields.wb.datasources[ds].table_ids) > 1 if ds in fields.wb.datasources else False
        self.here: str | None = None  # the related table whose row is read now. "": the row holds the columns themselves
        self.first: dict = {}  # what is worked out once, before any row loop: (its name, its DAX)
        self.f, self.names, self.ds = fields, names, ds
        self.on_mark = False  # inside a total of an INCLUDE or EXCLUDE formula
        self.notes: list[str] = []
        self.params: dict[str, str] = {}
        self.n = 0

    # ---- entry points ---------------------------------------------------

    def row(self, node) -> str:
        """Value for one row (calculated column, or inside an iterator)."""
        return self.value(node, False)

    def agg(self, node) -> str:
        return self.value(node, True)

    def wrap(self, dax: str) -> str:
        """Read parameters once, outside any row loop."""
        if not self.params and not self.first:
            return dax
        lines = [f"VAR {v} = {self.names.param_measure(p)}" for p, v in self.params.items()]
        lines += [f"VAR {v} = {x}" for v, x in self.first.values()]
        return "\n".join(lines) + "\nRETURN\n    " + dax

    def note(self, message: str) -> None:
        if message not in self.notes:
            self.notes.append(message)

    # ---- helpers ----------------------------------------------------------

    @contextmanager
    def on(self, home: str):
        """Read rows of this related table. Fields of other tables are looked up from there."""
        before, self.here = self.here, home
        try:
            yield
        finally:
            self.here = before

    def start(self, n) -> str:
        """The related table a row formula starts on, or "" when it reads no field."""
        return self.f.home(self.ds, n) if self.f.node_tables(self.ds, n) else ""

    def seen(self, d, column: str) -> str:
        """A column holding d, as the current row sees it."""
        return column if not self.here or self.f.home(self.ds, d) == self.here else f"RELATED({column})"

    def key(self, d) -> str:
        """The column of a field that a level-of-detail expression groups by."""
        return self.names.column(self.ds, d.name) if isinstance(d, F.Ref) else self.names.key_column(self.ds, d)

    def type(self, n) -> str:
        return self.f.type(self.ds, n)

    def in_place(self, name: str) -> bool:
        """True if a row formula cannot be a calculated column, because its value depends on the sheet."""
        return (self.f.uses_param(self.ds, name) or bool(self.context) and self.f.holds_lod(self.ds, F.Ref(name))
                or bool(self.f.sheet_lods(self.ds, F.Ref(name))))

    def once_before(self, key, dax) -> str:
        """Work something out once, outside every row loop, and give its name. dax: a function that writes it."""
        if key not in self.first:
            text = dax()  # this can add what it needs, which then comes first
            self.first[key] = (f"_f{len(self.first) + 1}", text)
        return self.first[key][0]

    def passing(self, home: str) -> str:
        """The rows that pass the sheet's context filters. A formula inside such a filter still reads all rows."""
        if any(self.f.home(self.ds, c) != home for c in self.context):
            raise Unsupported("a context filter on another related table than the FIXED formula")

        def rows():
            context, self.context = self.context, ()
            try:
                tests = " && ".join(self.truth(c, False) for c in context)
            finally:
                self.context = context
            return f"FILTER(ALL({quote_table(self.names.table(self.ds, home))}), {tests})"
        return self.once_before(("passing", home), rows)

    def nullable(self, n) -> bool:
        if isinstance(n, F.Lit):
            return n.type == "null"
        if isinstance(n, F.Ref):
            return not self.f.is_param(n)
        if isinstance(n, F.Un):
            return self.nullable(n.arg)
        if isinstance(n, F.Bin):
            return n.op in "/%^" or self.nullable(n.left) or self.nullable(n.right)
        if isinstance(n, F.Call):
            if n.name in ("ZN", "ISNULL", "COUNT", "COUNTD", "TODAY", "NOW", "PI"):
                return False
            if n.name == "IFNULL":
                return self.nullable(n.args[1])
        return True

    def guarded(self, nodes, template: str, agg: bool) -> str:
        """Fill template with the values, giving BLANK if any of them is null."""
        slots, lets = [], []
        for n in nodes:
            v = self.value(n, agg)
            if self.nullable(n):
                self.n += 1
                lets.append((f"_v{self.n}", v))
                v = f"_v{self.n}"
            slots.append(v)
        body = template.format(*slots)
        if not lets:
            return body
        test = " || ".join(f"ISBLANK({n})" for n, _ in lets)
        heads = " ".join(f"VAR {n} = {v}" for n, v in lets)
        return f"({heads} RETURN IF({test}, BLANK(), {body}))"

    # ---- values -------------------------------------------------------------

    def value(self, n, agg: bool) -> str:
        if self.many and not agg and self.here is None:
            with self.on(self.start(n)):
                return self.value(n, agg)
        if isinstance(n, F.Lit):
            return self.literal(n)
        if isinstance(n, F.Given):
            return n.dax
        if isinstance(n, F.Ref):
            return self.ref(n, agg)
        if self.type(n) == "boolean" and not isinstance(n, (F.If, F.Lod)) and not (
                isinstance(n, F.Call) and (n.name in ("IIF", "IFNULL") or F.is_aggregate(n))):
            if not self.nullable(n):
                return f"({self.truth(n, agg)})"
            return f"IF({self.truth(n, agg)}, TRUE(), IF({self.truth(n, agg, False)}, FALSE()))"
        if isinstance(n, F.Un):
            return self.guarded([n.arg], "(-{0})", agg)
        if isinstance(n, F.Bin):
            return self.binary(n, agg)
        if isinstance(n, F.If):
            return self.if_(n, agg)
        if isinstance(n, F.Lod):
            return self.lod(n, agg)
        if isinstance(n, F.Call):
            return self.call(n, agg)
        raise Unsupported(f"{type(n).__name__} is not supported")

    def literal(self, n: F.Lit) -> str:
        if n.type == "string":
            return text(n.value)
        if n.type == "boolean":
            return "TRUE()" if n.value else "FALSE()"
        if n.type == "null":
            return "BLANK()"
        if n.type == "date":
            return "DATE({}, {}, {})".format(*n.value[:3])
        if n.type == "datetime":
            return "(DATE({}, {}, {}) + TIME({}, {}, {}))".format(*n.value)
        return repr(n.value)

    def ref(self, n: F.Ref, agg: bool) -> str:
        if self.f.is_param(n):
            if n.name not in self.f.wb.parameters:
                raise Unsupported(f"parameter [{n.name}] is missing from the workbook")
            return self.params.setdefault(n.name, f"_p{len(self.params) + 1}")
        if n.ds not in (None, self.ds):
            raise Unsupported("the formula mixes two data sources (a blend)")
        if self.f.is_agg(self.ds, n.name):
            if not agg:
                raise Unsupported(f"[{n.name}] is an aggregate used inside a row formula")
            if self.context and self.f.holds_lod(self.ds, n):
                return "(" + self.agg(self.f.tree(self.ds, n.name)) + ")"
            return self.names.measure_for(self.ds, n.name)
        if agg:
            raise Unsupported("a row field is used without an aggregation")
        if self.in_place(n.name):
            # Calculated columns are fixed at refresh, so a formula that reads a
            # parameter is worked out in place instead.
            return "(" + self.row(self.f.tree(self.ds, n.name)) + ")"
        return self.seen(n, self.names.column(self.ds, n.name))

    def binary(self, n: F.Bin, agg: bool) -> str:
        a, b = self.type(n.left), self.type(n.right)
        if n.op == "+" and "string" in (a, b):
            parts = self.chain(n)
            return self.guarded(parts, " & ".join("{%d}" % i for i in range(len(parts))).join("()"), agg)
        if n.op == "-" and {a, b} <= {"date", "datetime"}:
            return self.guarded([n.left, n.right], "CONVERT({0} - {1}, DOUBLE)", agg)
        if n.op == "*":
            return self.guarded([n.left, n.right], "({0} * {1})", agg)
        if n.op == "/":
            return self.guarded([n.left, n.right], "DIVIDE({0}, {1})", agg)
        if n.op == "%":
            return self.guarded([n.left, n.right], "({0} - {1} * TRUNC(DIVIDE({0}, {1})))", agg)
        if n.op == "^":
            return self.guarded([n.left, n.right], "POWER({0}, {1})", agg)
        return self.guarded([n.left, n.right], "({0} %s {1})" % n.op, agg)

    def chain(self, n) -> list:
        if isinstance(n, F.Bin) and n.op == "+" and self.type(n) == "string":
            return self.chain(n.left) + self.chain(n.right)
        return [n]

    def if_(self, n: F.If, agg: bool) -> str:
        other = self.value(n.other, agg) if n.other is not None else "BLANK()"
        if len(n.branches) == 1:
            c, v = n.branches[0]
            return f"IF({self.truth(c, agg)}, {self.value(v, agg)}, {other})"
        arms = ", ".join(f"{self.truth(c, agg)}, {self.value(v, agg)}" for c, v in n.branches)
        return f"SWITCH(TRUE(), {arms}, {other})"

    def lod(self, n: F.Lod, agg: bool) -> str:
        if self.on_mark and not agg and n.kind in ("INCLUDE", "EXCLUDE"):  # the filters of the mark are the fields of the sheet
            self.on_mark = False
            inner = self.agg(n.expr)
            self.on_mark = True
            return f"CALCULATE({', '.join([inner] + [f'ALLSELECTED({self.key(d)})' for d in n.dims if n.kind == 'EXCLUDE'])})"
        if agg:
            raise Unsupported("a level-of-detail expression is used without an outer aggregation")
        if n.kind not in ("FIXED", "TABLE"):
            raise Unsupported(f"{n.kind} level-of-detail expressions depend on the sheet they are on")
        if self.f.node_uses_param(self.ds, n) and not self.inline:
            raise Unsupported("a level-of-detail expression that reads a parameter")
        if any(self.f.node_uses_param(self.ds, d) for d in n.dims):
            raise Unsupported("a level-of-detail expression grouped by a formula that reads a parameter")
        if self.context and any(self.f.holds_lod(self.ds, d) for d in n.dims):
            raise Unsupported("a FIXED formula grouped by another one, after a context filter")
        if self.context and not n.dims:
            keep, everywhere = f"KEEPFILTERS({self.passing(self.f.home(self.ds, n))})", len(self.f.wb.datasources[self.ds].table_ids) > 1
            table = "" if everywhere else quote_table(self.names.table(self.ds, self.f.home(self.ds, n)))
            return self.once_before(n, lambda: f"CALCULATE({self.agg(n.expr)}, ALL({table}), {keep})")
        table = quote_table(self.names.table(self.ds, self.f.home(self.ds, n)))
        inner = self.agg(n.expr)
        keep = f", KEEPFILTERS({self.passing(self.f.home(self.ds, n))})" if self.context else ""
        home = self.f.home(self.ds, n)
        everywhere = self.many and (self.inline or any(self.f.home(self.ds, d) != home for d in n.dims))
        if not n.dims:
            return f"CALCULATE({inner}, ALL({'' if everywhere else table}))"
        columns = [self.key(d) for d in n.dims]
        if everywhere:  # filters on related tables must not reach it either
            self.n += 1
            lets = " ".join(f"VAR _d{self.n}_{i} = {self.seen(d, c)}" for i, (d, c) in enumerate(zip(n.dims, columns)))
            same = ", ".join(f"TREATAS({{_d{self.n}_{i}}}, {c})" for i, c in enumerate(columns))
            return f"({lets} RETURN CALCULATE({inner}, ALL(), {same}{keep}))"
        dims = ", ".join(columns)
        return f"CALCULATE({inner}, ALLEXCEPT({table}, {dims}){keep})"

    def thousands(self) -> str:
        """A comma after each digit that is followed by 3, 6, 9, ... more digits and then something else."""
        self.n += 1
        t, i, end = f"_t{self.n}", f"_i{self.n}", f"_e{self.n}"
        def digit(at):  # a space is added, so that there is always a character after the last digit
            return f'UNICODE(MID({t} & " ", {at}, 1))'
        after = (f"MINX(FILTER(GENERATESERIES({i} + 1, LEN({t}) + 1), VAR _u = {digit('[Value]')} RETURN _u < 48 || _u > 57), [Value]) - {i} - 1")
        return (f'(VAR {t} = {{0}} RETURN CONCATENATEX(GENERATESERIES(1, LEN({t})), VAR {i} = [Value] VAR _c = {digit(i)} VAR {end} = {after} '
                f'RETURN MID({t}, {i}, 1) & IF(_c >= 48 && _c <= 57 && {end} > 0 && MOD({end}, 3) = 0, ","), "", [Value]) & "")')

    # ---- truth --------------------------------------------------------------

    def truth(self, n, agg: bool, want: bool = True) -> str:
        """DAX that is TRUE only when n is definitely `want`; null is neither."""
        if self.many and not agg and self.here is None:
            with self.on(self.start(n)):
                return self.truth(n, agg, want)
        if isinstance(n, F.Un) and n.op == "NOT":
            return self.truth(n.arg, agg, not want)
        if isinstance(n, F.Bin) and n.op in ("AND", "OR"):
            joiner = "&&" if (n.op == "AND") == want else "||"
            return f"({self.truth(n.left, agg, want)} {joiner} {self.truth(n.right, agg, want)})"
        if isinstance(n, F.Bin) and n.op in COMPARE:
            return self.compare(n if want else F.Bin(OPPOSITE[n.op], n.left, n.right), agg)
        if isinstance(n, F.In):
            tests = [F.Bin("=" if want else "!=", n.arg, v) for v in n.values]
            return "(" + (" || " if want else " && ").join(self.compare(t, agg) for t in tests) + ")"
        if isinstance(n, F.Lit) and n.type == "boolean":
            return "TRUE()" if n.value == want else "FALSE()"
        if isinstance(n, F.Call):
            if n.name == "ISNULL":
                inner = f"ISBLANK({self.value(n.args[0], agg)})"
                return inner if want else f"NOT {inner}"
            if n.name in ("CONTAINS", "STARTSWITH", "ENDSWITH"):
                s, x = (self.value(a, agg) for a in n.args)
                core = {"CONTAINS": f"CONTAINSSTRINGEXACT({s}, {x})",
                        "STARTSWITH": f"EXACT(LEFT({s}, LEN({x})), {x})",
                        "ENDSWITH": f"EXACT(RIGHT({s}, LEN({x})), {x})"}[n.name]
                guards = [f"NOT ISBLANK({v})" for a, v in zip(n.args, (s, x)) if self.nullable(a)]
                solid = isinstance(n.args[1], F.Lit) and n.args[1].value
                if want and solid:
                    return core
                return "(" + " && ".join(guards + [core if want else f"NOT {core}"]) + ")"
            if n.name not in ("IIF", "IFNULL") and not F.is_aggregate(n):
                raise Unsupported(f"there is no rule for {n.name}")
        v = self.value(n, agg)
        return f"({v} == {'TRUE()' if want else 'FALSE()'})"

    def compare(self, n: F.Bin, agg: bool) -> str:
        a, b = self.value(n.left, agg), self.value(n.right, agg)
        guards = [f"NOT ISBLANK({v})" for x, v in ((n.left, a), (n.right, b)) if self.nullable(x)]
        if "string" in (self.type(n.left), self.type(n.right)):
            if n.op in ("=", "!="):
                core = f"EXACT({a}, {b})"
                if n.op == "!=":
                    core = "NOT " + core
                elif any(isinstance(x, F.Lit) and x.value for x in (n.left, n.right)):
                    guards = []  # a null can never equal a real text
            else:
                self.note("Text order (< or >) can differ between Tableau and Power BI.")
                core = f"{a} {n.op} {b}"
        else:
            core = f"{a} {COMPARE[n.op]} {b}"
            if n.op == "=" and guards:
                guards = guards[:1] if len(guards) == 2 else []  # == never treats BLANK as 0
        return "(" + " && ".join(guards + [core]) + ")" if guards else core if core.startswith("EXACT") else f"({core})"

    # ---- functions ----------------------------------------------------------

    def call(self, n: F.Call, agg: bool) -> str:
        name, args = n.name, n.args
        if F.is_table_calc(n):
            raise Unsupported(f"{name} is a table calculation, which depends on the sheet layout")
        if F.is_aggregate(n):
            return self.aggregate(n)
        if name in SIMPLE:
            need = SIMPLE[name].count("{")
            if name not in ("CEILING", "FLOOR") and "{1}" in SIMPLE[name] and len(args) < 2:
                raise Unsupported(f"{name} with {len(args)} argument")
            if need and len(args) > 3:
                raise Unsupported(f"{name} with {len(args)} arguments")
            return self.guarded(args, SIMPLE[name], agg)
        if name == "ROUND":
            return self.guarded(args, "ROUND({0}, 0)" if len(args) == 1 else "ROUND({0}, {1})", agg)
        if name == "LOG":
            return self.guarded(args, "LOG({0}, 10)" if len(args) == 1 else "LOG({0}, {1})", agg)
        if name == "MID":
            return self.guarded(args, "MID({0}, {1}, 2147483647)" if len(args) == 2 else "MID({0}, {1}, {2})", agg)
        if name == "FIND":
            return self.guarded(args, "FIND({1}, {0}, 1, 0)" if len(args) == 2 else "FIND({1}, {0}, {2}, 0)", agg)
        if name in ("MIN", "MAX"):
            return self.guarded(args, name + "({0}, {1})", agg)
        if name == "ZN":
            return f"COALESCE({self.value(args[0], agg)}, 0)"
        if name == "IFNULL":
            return f"COALESCE({self.value(args[0], agg)}, {self.value(args[1], agg)})"
        if name == "IIF":
            t, a = self.truth(args[0], agg), self.value(args[1], agg)
            f = self.truth(args[0], agg, False)
            unknown = self.value(args[3], agg) if len(args) > 3 else "BLANK()"
            return f"IF({t}, {a}, IF({f}, {self.value(args[2], agg)}, {unknown}))"
        if name == "PROPER":
            # A letter is a capital after anything that is no letter or digit. " " & text shifts the text by one: the character before.
            before = 'MID(" " & {0}, [Value], 1)'
            joins = f'NOT EXACT(UPPER({before}), LOWER({before})) || CONTAINSSTRINGEXACT("0123456789", {before})'
            return self.guarded(args, f'CONCATENATEX(GENERATESERIES(1, LEN({{0}})), IF({joins}, LOWER(MID({{0}}, [Value], 1)), '
                                      'UPPER(MID({0}, [Value], 1))), "", [Value], ASC)', agg)
        if name == "TRIM":
            self.note("Power BI's TRIM also shortens repeated spaces inside the text.")
            return self.guarded(args, "TRIM({0})", agg)
        if name == "SPLIT":
            return self.split(args, agg)
        if name == "STR":
            if self.type(args[0]) == "string":
                return self.value(args[0], agg)
            if self.type(args[0]) != "integer":
                self.note("STR of a decimal or date can be written differently in Power BI.")
            return self.guarded(args, '({0} & "")', agg)
        if name == "FLOAT":
            return self.guarded(args, "IFERROR(VALUE({0}), BLANK())" if self.type(args[0]) == "string" else "CONVERT({0}, DOUBLE)", agg)
        if name in ("TODAY", "NOW"):
            self.note("Power BI online uses UTC for today and now. A column that reads them moves on only when the data is refreshed, so refresh once a day.")
            return name + "()"
        if name in ("DATEPART", "DATETRUNC", "DATENAME", "DATEADD", "DATEDIFF"):
            return self.date_part(name, args, agg)
        if name in ("DATE", "DATETIME"):
            kind = self.type(args[0])
            if kind == "date" or (kind == "datetime" and name == "DATETIME"):
                return self.value(args[0], agg)
            if kind == "datetime":
                return self.guarded(args, TRUNC["day"], agg)
            if kind == "string":
                self.note("Text turned into a date is read using the model's language settings.")
                return self.guarded(args, "IFERROR(DATEVALUE({0}), BLANK())", agg)
        if name == "DATEPARSE":
            return self.dateparse(args, agg)
        if name == "REGEXP_REPLACE" and len(args) == 3 and [getattr(a, "value", None) for a in args[1:]] == [THOUSANDS, "$0,"]:
            self.note("Thousands separators are added everywhere in the text, as if REGEXP_REPLACE changes every match.")
            return self.guarded(args[:1], self.thousands(), agg)
        if name == "USERNAME":
            self.note("User names differ between Tableau and Power BI.")
            return "USERPRINCIPALNAME()"
        raise Unsupported(f"there is no rule for {name}")

    def split(self, args, agg: bool) -> str:
        sep, pos = args[1], args[2]
        if not (isinstance(sep, F.Lit) and isinstance(pos, F.Lit) and isinstance(pos.value, int)):
            raise Unsupported("SPLIT with a changing separator or position")
        fn = "PATHITEM"
        self.note("SPLIT assumes the text does not contain the | character.")
        return self.guarded(args[:1], f'COALESCE({fn}(SUBSTITUTE({{0}}, {text(sep.value)}, "|"), {pos.value}), "")', agg)

    def date_part(self, name: str, args, agg: bool) -> str:
        if not (isinstance(args[0], F.Lit) and args[0].type == "string"):
            raise Unsupported(f"{name} with a changing date part")
        part = args[0].value.lower()
        typed = args[{"DATEPART": 2, "DATENAME": 2, "DATETRUNC": 2, "DATEDIFF": 3}.get(name, 9):][:1]  # the first day of the week, if given
        if part in ("week", "weekday") and name != "DATEADD":
            monday = self.f.week_start(self.ds, *typed)
            if part == "week" and not typed and not self.f.wb.datasources[self.ds].week_start:
                self.note(SUNDAY)
            if monday and (part == "weekday" and name == "DATEPART" or name == "DATEDIFF"):
                raise Unsupported(f"{name} with '{part}' where weeks start on Monday")
            if part == "week" and name in ("DATEPART", "DATETRUNC"):
                return self.guarded(args[1:2], (PARTS if name == "DATEPART" else TRUNC)[part] % (monday + 1), agg)
        if name == "DATEPART" and part in PARTS:
            return self.guarded(args[1:2], PARTS[part], agg)
        if name == "DATETRUNC" and part in TRUNC:
            return self.guarded(args[1:2], TRUNC[part], agg)
        if name == "DATENAME":
            form = {"month": "MMMM", "weekday": "dddd", "year": "yyyy", "day": "%d"}.get(part)
            if form:
                return self.guarded(args[1:2], 'FORMAT({0}, "%s", "en-US")' % form, agg)
        if name == "DATEADD":
            step = {"day": "({1} + {0})", "week": "({1} + 7 * {0})", "month": "EDATE({1}, {0})",
                    "quarter": "EDATE({1}, 3 * {0})", "year": "EDATE({1}, 12 * {0})",
                    "hour": "({1} + {0} / 24)", "minute": "({1} + {0} / 1440)"}.get(part)
            if step and step[:5] == "EDATE" and self.type(args[2]) != "date":
                step = step.replace("{1}", "INT({1})") + " + MOD({1}, 1)"  # EDATE drops the time of day
                step = f"({step})"
            if step:
                return self.guarded(args[1:3], step, agg)
        if name == "DATEDIFF" and part in ("day", "week", "month", "quarter", "year", "hour", "minute", "second"):
            return self.guarded(args[1:3], "DATEDIFF({0}, {1}, %s)" % part.upper(), agg)
        raise Unsupported(f"{name} with '{part}'")

    def dateparse(self, args, agg: bool) -> str:
        if not (isinstance(args[0], F.Lit) and args[0].type == "string"):
            raise Unsupported("DATEPARSE with a changing format")
        fmt = args[0].value
        if fmt in ("MMM", "MMMM"):  # a month alone is in the year 1900, as in Tableau's data engine
            months = ", ".join(f'"{m}", {n}, "{m[:3]}", {n}' if m != "May" else f'"May", {n}' for n, m in enumerate(MONTHS, 1))
            return self.guarded(args[1:2], f"(VAR _m = SWITCH(TRIM({{0}}), {months}) RETURN IF(ISBLANK(_m), BLANK(), DATE(1900, _m, 1)))", agg)
        at = {k: fmt.find(k) + 1 for k in ("yyyy", "MM", "dd")}
        rest = fmt.replace("yyyy", "").replace("MM", "").replace("dd", "")
        if not at["yyyy"] or set(rest) - set(" -/._,") or fmt.count("M") not in (0, 2) or fmt.count("d") not in (0, 2):
            raise Unsupported(f"DATEPARSE with the format {fmt}")
        y = f"VALUE(MID({{0}}, {at['yyyy']}, 4))"
        m = f"VALUE(MID({{0}}, {at['MM']}, 2))" if at["MM"] else "1"
        d = f"VALUE(MID({{0}}, {at['dd']}, 2))" if at["dd"] else "1"
        if fmt != "yyyy":
            self.note(f"Text that is not written exactly like {fmt} becomes an empty date. Tableau also reads 5 for 05.")
        # DATE turns month 13 into January, so the date must read the same as the text.
        return self.guarded(args[1:2], f"IFERROR((VAR _d = DATE({y}, {m}, {d}) RETURN IF(FORMAT(_d, {text(fmt)}, \"en-US\") = TRIM({{0}}), _d)), BLANK())", agg)

    # ---- aggregates -----------------------------------------------------------

    def aggregate(self, n: F.Call) -> str:
        name, arg = n.name, n.args[0]
        if self.f.node_is_agg(self.ds, arg):
            raise Unsupported(f"{name} of something that is already aggregated")
        table = quote_table(self.names.table(self.ds, self.f.home(self.ds, arg)))
        if isinstance(arg, F.Ref) and self.type(arg) == "table":
            if name != "COUNT":
                raise Unsupported(f"{name} of a whole table")
            return f"COUNTROWS({table})"
        column = isinstance(arg, F.Ref) and not self.f.is_param(arg) and not self.in_place(arg.name)
        rows = table
        by_sheet = self.f.sheet_lods(self.ds, arg)
        if by_sheet and name not in ONCE | {"MIN", "MAX", "ATTR"}:
            raise Unsupported(f"{name} of an INCLUDE or EXCLUDE formula")
        if any(self.f.node_uses_param(self.ds, d) for n in by_sheet for d in n.dims):
            raise Unsupported("a level-of-detail expression grouped by a formula that reads a parameter")
        once = self.f.counted_once(self.ds, arg) if name in ONCE or by_sheet else None
        if by_sheet and (once is None or self.many and any(self.f.node_tables(self.ds, d) != {self.f.home(self.ds, arg)} for d in once[0])):
            raise Unsupported("a total that mixes an INCLUDE or EXCLUDE formula with a field of the row or of another table")
        if once:  # Tableau takes each result of a level-of-detail expression once, not once per row
            keys = [self.key(d) for d in once[0]]
            rows = f"SUMMARIZE({table}, {', '.join(keys)})" if keys else f"FILTER({{1}}, NOT ISEMPTY({table}))"
            arg, column = once[1], False
        with self.on("" if once else self.f.home(self.ds, arg)):
            before, self.on_mark = self.on_mark, bool(by_sheet)
            inner = self.row(arg)
            self.on_mark = before
        if name == "ATTR":
            lo = f"MIN({inner})" if column else f"MINX({rows}, {inner})"
            hi = f"MAX({inner})" if column else f"MAXX({rows}, {inner})"
            many = '"*"' if self.type(arg) == "string" else "BLANK()"
            return f"(VAR _lo = {lo} VAR _hi = {hi} RETURN IF(_lo = _hi, _lo, {many}))"
        if name == "COUNTD":
            self.note("Distinct counts treat upper and lower case as the same text in Power BI.")
            if column:
                return f"IF(COUNTROWS({table}) > 0, DISTINCTCOUNTNOBLANK({inner}) + 0)"
            return f'IF(COUNTROWS({table}) > 0, COUNTROWS(FILTER(DISTINCT(SELECTCOLUMNS({table}, "v", {inner})), NOT ISBLANK([v]))) + 0)'
        if name == "PERCENTILE":
            k = self.literal(n.args[1]) if isinstance(n.args[1], F.Lit) else None
            if k is None:
                raise Unsupported("PERCENTILE with a changing percentage")
            return f"PERCENTILEX.INC({rows}, {inner}, {k})"
        if name not in AGG:
            raise Unsupported(f"there is no rule for {name}")
        if self.type(arg) == "boolean" and name in ("MIN", "MAX"):
            self.n += 1
            m = f"_b{self.n}"
            one = f"(VAR {m} = {inner} RETURN IF(ISBLANK({m}), BLANK(), INT({m})))"
            return f"(VAR {m}x = {name}X({rows}, {one}) RETURN IF(ISBLANK({m}x), BLANK(), {m}x = 1))"
        fn = AGG[name]
        if column:
            out = f"{fn}({inner})"
        else:
            iterator = {"STDEV.S": "STDEVX.S", "STDEV.P": "STDEVX.P", "VAR.S": "VARX.S", "VAR.P": "VARX.P"}.get(fn, fn + "X")
            out = f"{iterator}({rows}, {inner})"
        # 0 when rows exist but all are null; blank when there are no rows at all.
        return f"IF(COUNTROWS({table}) > 0, {out} + 0)" if name == "COUNT" else out
