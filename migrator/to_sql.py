"""Translate a parsed Tableau formula into Hyper SQL.

Tableau answers extract-based sheets by running SQL on Hyper. Doing the same
gives expected numbers that do not depend on the DAX conversion in any way.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date

from . import formula as F
from .data import quote
from .fields import Fields
from .to_dax import ONCE, Unsupported

TODAY = "/* today */"  # marks numbers that hold for one day only
SIMPLE = {
    "ABS": "abs({0})", "SQRT": "sqrt({0})", "SQUARE": "power({0}, 2)", "POWER": "power({0}, {1})",
    "EXP": "exp({0})", "LN": "ln({0})", "SIGN": "sign({0})", "CEILING": "ceil({0})", "FLOOR": "floor({0})",
    "INT": "trunc({0})", "FLOAT": "cast({0} as double precision)",
    "LEN": "length({0})", "UPPER": "upper({0})", "LOWER": "lower({0})", "TRIM": "trim({0})",
    "PROPER": "initcap({0})", "LTRIM": "ltrim({0})", "RTRIM": "rtrim({0})", "LEFT": "left({0}, {1})", "RIGHT": "right({0}, {1})",
    "REPLACE": "replace({0}, {1}, {2})", "SPLIT": "split_part({0}, {1}, {2})",
    "CONTAINS": "(strpos({0}, {1}) > 0)", "FIND": "strpos({0}, {1})",
    "STARTSWITH": "(left({0}, length({1})) = {1})", "ENDSWITH": "(right({0}, length({1})) = {1})",
    "ISNULL": "({0} IS NULL)", "IFNULL": "coalesce({0}, {1})", "ZN": "coalesce({0}, 0)",
    "STR": "cast({0} as text)", "DATE": "cast({0} as date)", "DATETIME": "cast({0} as timestamp)",
    "YEAR": "extract(year from {0})", "MONTH": "extract(month from {0})", "DAY": "extract(day from {0})",
    "QUARTER": "extract(quarter from {0})",
    "SIN": "sin({0})", "COS": "cos({0})", "TAN": "tan({0})", "PI": "pi()",
    "IIF": "(CASE WHEN {0} THEN {1} WHEN NOT ({0}) THEN {2} END)",
}
AGG = {"SUM": "sum", "AVG": "avg", "MIN": "min", "MAX": "max", "COUNT": "count", "STDEV": "stddev_samp",
       "STDEVP": "stddev_pop", "VAR": "var_samp", "VARP": "var_pop"}


def total_of(name: str, value: str) -> str:
    """An average of whole numbers would be rounded to six decimals, so it is worked out on real numbers."""
    return f"avg(cast({value} as double precision))" if name == "AVG" else f"{AGG[name]}({value})"


class ToSql:
    def __init__(self, fields: Fields, ds: str, params: dict[str, str] | None = None, onces: list | None = None, lods: list | None = None):
        self.f, self.ds = fields, ds
        self.many = len(fields.wb.datasources[ds].table_ids) > 1
        self.params = params or {}
        self.here: str | None = None  # the related table whose row is read now. Fields of other tables are looked up
        self.inside = False  # within a FIXED formula, whose rows are those of `here`
        self.onces = onces  # keys of FIXED results inside longer formulas; column "__once0" is 1 on one row for each
        self.lods = lods  # (kind, fields, value) of INCLUDE and EXCLUDE formulas; column "__lod0" holds the result on each row

    def text(self, v: str) -> str:
        return "'" + v.replace("'", "''") + "'"

    @contextmanager
    def on(self, home: str, inside: bool = False):
        before = self.here, self.inside
        self.here, self.inside = home, inside
        try:
            yield
        finally:
            self.here, self.inside = before

    def look_up(self, table: str, column: str) -> str:
        """A field of another related table, for the row of the table being read."""
        from .links import path  # links.py uses this module
        steps = path(self.f.links.get(self.ds, []), self.here, table)
        others = [k.other(at) for k, at in steps]
        return (f"(SELECT {quote(table)}.{column} FROM {', '.join(f'{{table:{o}}} AS {quote(o)}' for o in others)} "
                f"WHERE {' AND '.join(f'{k.left_sql} = {k.right_sql}' for k, _ in steps)})")

    def sql(self, n) -> str:
        s = self.sql
        if self.many and self.here is None and not self.f.node_is_agg(self.ds, n):
            with self.on(self.f.home(self.ds, n) if self.f.node_tables(self.ds, n) else ""):
                return s(n)
        if isinstance(n, F.Lit):
            if n.type == "string":
                return self.text(n.value.replace("\r\n", "\n"))
            if n.type == "boolean":
                return "TRUE" if n.value else "FALSE"
            if n.type == "null":
                return "NULL"
            if n.type == "date":
                return "DATE '{:04d}-{:02d}-{:02d}'".format(*n.value[:3])
            if n.type == "datetime":
                return "TIMESTAMP '{:04d}-{:02d}-{:02d} {:02d}:{:02d}:{:02d}'".format(*n.value)
            return repr(n.value) if n.type == "integer" else f"cast({n.value!r} as double precision)"
        if isinstance(n, F.Ref):
            if self.f.is_param(n):
                p = self.f.wb.parameters[n.name]
                v = self.params.get(n.name, p.value)
                return self.text(v) if p.datatype == "string" else s(F.parse(v))
            col = self.f.column(self.ds, n.name)
            if col.is_calc:
                return "(" + s(self.f.tree(self.ds, n.name)) + ")"
            name = quote(col.remote or col.name)
            if self.here and col.table != self.here:
                return self.look_up(col.table, name)
            return f"{quote(col.table)}.{name}" if self.many else name
        if isinstance(n, F.Given):
            return n.sql
        if isinstance(n, F.Un):
            return f"(NOT {s(n.arg)})" if n.op == "NOT" else f"(-{s(n.arg)})"
        if isinstance(n, F.Bin):
            a, b = s(n.left), s(n.right)
            if n.op == "+" and self.f.type(self.ds, n) == "string":
                return f"({a} || {b})"
            if n.op == "/":
                return f"(cast({a} as double precision) / nullif({b}, 0))"
            if n.op == "^":
                return f"power({a}, {b})"
            x, y = self.f.type(self.ds, n.left), self.f.type(self.ds, n.right)
            if n.op == "-" and "datetime" in (x, y) and {x, y} <= {"date", "datetime"}:
                return f"(extract(epoch from (cast({a} as timestamp) - cast({b} as timestamp))) / 86400.0)"
            if n.op in ("+", "-") and "datetime" in (x, y) and {x, y} & {"integer", "real"}:
                when, days = (a, b) if x == "datetime" else (b, a)
                return f"({when} {n.op} cast(({days}) * 86400 as integer) * INTERVAL '1' second)"
            return f"({a} {'<>' if n.op == '!=' else n.op} {b})"
        if isinstance(n, F.In):
            return f"({s(n.arg)} IN ({', '.join(s(v) for v in n.values)}))"
        if isinstance(n, F.If):
            arms = " ".join(f"WHEN {s(c)} THEN {s(v)}" for c, v in n.branches)
            other = f" ELSE {s(n.other)}" if n.other is not None else ""
            return f"(CASE {arms}{other} END)"
        if isinstance(n, F.Call):
            return self.call(n)
        if isinstance(n, F.Lod) and n.kind in ("FIXED", "TABLE"):
            home = self.f.home(self.ds, n) if self.many else ""
            source = f"{{fixed:{home}}} AS {quote(home)}" if self.many else "{fixed:} AS __all"
            same = " AND ".join(f"__k{i} IS NOT DISTINCT FROM {s(d)}" for i, d in enumerate(n.dims))
            with self.on(home, True):
                keys, value = [s(d) for d in n.dims], s(n.expr)
            if not n.dims:
                return f"(SELECT {value} FROM {source})"
            return (f"(SELECT __v FROM (SELECT {', '.join(f'{k} AS __k{i}' for i, k in enumerate(keys))}, {value} AS __v "
                    f"FROM {source} GROUP BY {', '.join(str(i + 1) for i in range(len(keys)))}) AS __lod WHERE {same})")
        if isinstance(n, F.Lod) and self.lods is not None:
            entry = (n.kind, *([ToSql(self.f, self.ds, self.params).sql(d) for d in part] for part in (n.dims, [n.expr])))
            if entry not in self.lods:
                self.lods.append(entry)
            return f'"__lod{self.lods.index(entry)}"'
        raise Unsupported("no expected value for this level-of-detail expression")

    def once(self, node):
        """For a total of level-of-detail results: (their keys, the value, the total of a column named v)."""
        while isinstance(node, F.Ref) and not self.f.is_param(node):
            node = self.f.tree(self.ds, node.name)
        if not (isinstance(node, F.Call) and node.name in ONCE and node.name != "PERCENTILE"):
            return None
        once = None if self.f.sheet_lods(self.ds, node.args[0]) else self.f.counted_once(self.ds, node.args[0])
        if once is None:
            return None  # sql() works it out, or says why not
        total = "percentile_cont(0.5) within group (order by v)" if node.name == "MEDIAN" else total_of(node.name, "v")
        with self.on(self.f.home(self.ds, node.args[0]) if self.many else ""):
            return [self.sql(d) for d in once[0]], self.sql(once[1]), total

    def call(self, n: F.Call) -> str:
        if self.many and F.is_aggregate(n):
            home = self.f.home(self.ds, n.args[0])
            if self.inside and home != self.here:  # the rows repeat those of the other table
                if n.name not in ("MIN", "MAX", "COUNTD", "ATTR"):
                    raise Unsupported("no expected value for a FIXED total of one related table by a field of another")
                home = self.here
            with self.on(home):
                return self.work_out(n)
        return self.work_out(n)

    def work_out(self, n: F.Call) -> str:
        s, a = self.sql, n.args
        if F.is_aggregate(n):
            one = self.f.lod(self.ds, a[0])
            if n.name in ("SUM", "AVG", "MEDIAN") and one is not None and not one.dims and one.kind in ("FIXED", "TABLE"):
                return f"(CASE WHEN count(*) > 0 THEN {s(one)} END)"  # one result, so its total is that result
            once = self.f.counted_once(self.ds, a[0]) if n.name in ONCE else None
            if once:
                if self.onces is None or n.name == "PERCENTILE":
                    raise Unsupported("no expected value for a total of level-of-detail results inside a longer formula")
                keys = [s(d) for d in once[0]]
                if keys not in self.onces:
                    self.onces.append(keys)
                a = [F.Given("", f'(CASE WHEN "__once{self.onces.index(keys)}" = 1 THEN {s(once[1])} END)', "real")]
            if isinstance(a[0], F.Ref) and self.f.type(self.ds, a[0]) == "table":
                return "count(*)"
            if n.name == "COUNTD":
                return f"count(distinct {s(a[0])})"
            if n.name == "ATTR":
                x = s(a[0])
                many = "'*'" if self.f.type(self.ds, a[0]) == "string" else "NULL"
                return f"(CASE WHEN min({x}) = max({x}) THEN min({x}) WHEN min({x}) IS NULL THEN NULL ELSE {many} END)"
            if n.name == "MEDIAN":
                return f"percentile_cont(0.5) within group (order by {s(a[0])})"
            if n.name in AGG:
                return total_of(n.name, s(a[0]))
        if n.name in SIMPLE and not (n.name in ("FIND", "SPLIT", "IIF") and len(a) != SIMPLE[n.name].count("{") and n.name != "IIF"):
            return SIMPLE[n.name].format(*(s(x) for x in a))
        if n.name == "TODAY":
            return f"DATE '{date.today()}' {TODAY}"
        if n.name == "ROUND":
            return f"round(cast({s(a[0])} as double precision), {s(a[1]) if len(a) > 1 else 0})"
        if n.name in ("DATEPART", "DATETRUNC") and isinstance(a[0], F.Lit) and a[0].value in ("year", "quarter", "month", "day"):
            if n.name == "DATEPART":
                return f"extract({a[0].value} from {s(a[1])})"
            return f"date_trunc('{a[0].value}', cast({s(a[1])} as timestamp))"
        if n.name in ("DATEPART", "DATETRUNC") and isinstance(a[0], F.Lit) and a[0].value == "week":
            day, first = f"cast({s(a[1])} as date)", self.f.week_start(self.ds, *a[2:3])
            if n.name == "DATETRUNC":  # back to the last day on which a week starts
                return f"cast({day} - cast(mod(extract(dow from {day}) + 7 - {first}, 7) as integer) as timestamp)"
            # 1 January is always in week 1, and the number goes up on each day that starts a week.
            new_year = f"cast(date_trunc('year', {day}) as date)"
            return f"cast(floor(({day} - {new_year} + mod(extract(dow from {new_year}) + 7 - {first}, 7)) / 7.0) + 1 as integer)"
        if n.name == "DATEADD" and len(a) == 3 and isinstance(a[0], F.Lit) and a[0].value in ("day", "week", "month", "quarter", "year"):
            many, part = {"week": (7, "day"), "quarter": (3, "month"), "year": (12, "month")}.get(a[0].value, (1, a[0].value))
            return f"(cast({s(a[2])} as timestamp) + ({s(a[1])}) * {many} * INTERVAL '1' {part})"
        if n.name == "DATEDIFF" and len(a) == 3 and isinstance(a[0], F.Lit) and a[0].value in ("day", "month", "quarter", "year"):
            x, y = s(a[1]), s(a[2])
            if a[0].value == "day":
                return f"(cast({y} as date) - cast({x} as date))"
            count = {"year": "extract(year from {0})", "quarter": "(extract(year from {0}) * 4 + extract(quarter from {0}))",
                     "month": "(extract(year from {0}) * 12 + extract(month from {0}))"}[a[0].value]
            return f"({count.format(y)} - {count.format(x)})"
        form = {"month": "FMMonth", "weekday": "FMDay", "year": "YYYY", "day": "FMDD"}.get(a[0].value) if n.name == "DATENAME" and isinstance(a[0], F.Lit) else None
        if form:
            return f"to_char(cast({s(a[1])} as timestamp), '{form}')"
        if n.name == "DATEPARSE" and isinstance(a[0], F.Lit):
            return f"tableau.dateparse({self.text(a[0].value)}, {s(a[1])})"  # Tableau's own function
        if n.name == "REGEXP_REPLACE" and len(a) == 3:
            return f"tableau.regexp_replace({s(a[0])}, {s(a[1])}, {s(a[2])}, 'g')"  # Tableau's own function, for every match
        raise Unsupported(f"no expected value for {n.name} yet")
