"""Look up fields and work out what kind of formula each one is."""

from __future__ import annotations

from dataclasses import replace
from functools import lru_cache

from . import formula as F
from .model import Column, Workbook

NUMERIC = {"integer", "real"}
STRING_FUNCS = {"LEFT", "RIGHT", "MID", "UPPER", "LOWER", "TRIM", "LTRIM", "RTRIM", "REPLACE",
                "SPLIT", "STR", "CHAR", "SPACE", "DATENAME", "PROPER", "REGEXP_EXTRACT",
                "REGEXP_REPLACE", "USERNAME", "FULLNAME"}
INT_FUNCS = {"LEN", "FIND", "FINDNTH", "ASCII", "COUNT", "COUNTD", "YEAR", "MONTH", "DAY",
             "QUARTER", "WEEK", "DATEPART", "DATEDIFF", "INT", "SIGN", "DIV", "INDEX", "SIZE",
             "FIRST", "LAST", "RANK", "CEILING", "FLOOR"}
BOOL_FUNCS = {"CONTAINS", "STARTSWITH", "ENDSWITH", "ISNULL", "ISDATE", "REGEXP_MATCH", "ISMEMBEROF"}
FIRST_ARG = {"SUM", "MIN", "MAX", "ATTR", "ABS", "ZN", "IFNULL", "LOOKUP", "TOTAL", "ROUND",
             "MEDIAN", "PERCENTILE", "SQUARE"}


class Fields:
    """Answers questions about columns, following references between formulas."""

    def __init__(self, wb: Workbook):
        self.wb = wb
        self.links: dict[str, list] = {}  # data source -> checked relations, see links.py
        self.base: dict[str, str] = {}  # data source -> its largest related table, home of formulas that read none
        self.tree = lru_cache(None)(self._tree)
        self.uses_param = lru_cache(None)(self._uses_param)
        self.is_agg = lru_cache(None)(self._is_agg)
        self.tables_of = lru_cache(None)(self._tables_of)

    def column(self, ds: str, name: str) -> Column:
        col = self.wb.datasources[ds].columns.get(name)
        if col is None:
            raise F.FormulaError(f"field [{name}] is missing from the workbook")
        return col

    def _tree(self, ds: str, name: str):
        """Parsed formula of a calculated field, or None for a data column."""
        col = self.column(ds, name)
        if not col.is_calc:
            return None
        if col.calc_class == "tableau":
            return self.chosen_parts(F.parse(col.formula or ""))
        if col.calc_class == "categorical-bin":
            src = F.Ref(col.group_source)
            return F.If(tuple(
                (F.In(src, tuple(F.Lit(v, "string") for v in values)), F.Lit(label, "string"))
                for label, values in col.groups), src)
        p = self.wb.parameters.get(col.bin_param) if col.bin_param else None
        bin_size = float(col.bin_size or (p.value if p else 0) or 0)
        if col.calc_class == "bin" and bin_size > 0:
            def number(v: float):
                return F.Lit(int(v), "integer") if v.is_integer() else F.Lit(v, "real")
            x, size, peg = F.parse(col.formula), number(bin_size), number(float(col.bin_peg or 0))
            step = F.Call("FLOOR", (F.Bin("/", F.Bin("-", x, peg), size),))
            return F.Bin("+", F.Bin("*", step, size), peg)
        raise F.FormulaError(f"'{col.calc_class}' fields are not supported yet")

    def chosen_parts(self, node):
        """Write DATETRUNC([a parameter], day) as one branch for each date part the reader can choose. The same for the other date functions."""
        node = F.rebuild(node, self.chosen_parts)
        if not (isinstance(node, F.Call) and node.name in ("DATEPART", "DATETRUNC", "DATENAME", "DATEADD", "DATEDIFF")
                and node.args and isinstance(node.args[0], F.Ref) and self.is_param(node.args[0])):
            return node
        p = self.wb.parameters.get(node.args[0].name)
        if p is None or p.datatype != "string" or p.domain != "list" or not p.members or any(m.lower() not in DATE_WORDS for m in p.members):
            return node  # refused later: the date part could be anything
        return F.If(tuple((F.Bin("=", node.args[0], F.Lit(m, "string")), F.Call(node.name, (F.Lit(m.lower(), "string"), *node.args[1:])))
                          for m in p.members), None)

    def _tables_of(self, ds: str, name: str) -> frozenset[str]:
        t = self.tree(ds, name)
        if t is None:
            return frozenset({self.column(ds, name).table})
        used = self.node_tables(ds, t)
        return used if self.is_agg(ds, name) else self.hosted(ds, used)

    def node_tables(self, ds: str, node) -> frozenset[str]:
        """Ids of the related tables whose rows a formula is worked out on, one for each total in it."""
        if isinstance(node, F.Given):
            return frozenset({node.home} if node.home else ())
        if isinstance(node, F.Ref):
            for _ in self._refs(ds, node):  # raises for a blend
                pass
            return frozenset() if self.is_param(node) else self.tables_of(ds, node.name)
        used = frozenset().union(*(self.node_tables(ds, c) for c in F.children(node)))
        whole = isinstance(node, F.Lod) or (isinstance(node, F.Call) and F.is_aggregate(node))
        return self.hosted(ds, used) if whole else used

    def hosted(self, ds: str, used: frozenset[str]) -> frozenset[str]:
        """The one table whose rows lead to exactly one row of each other table, if there is one."""
        if len(used) < 2 or "" in used:
            return used
        return frozenset(next(([h] for h in sorted(used) if all(self.leads_to_one(ds, h, o) for o in used)), used))

    def leads_to_one(self, ds: str, start: str, end: str) -> bool:
        """True if each row of a table has exactly one row in the other, and no row of either is left over."""
        from .links import path
        from .to_dax import Unsupported
        try:
            return all(k.step(at)[0] and not k.left_lost and not k.right_lost for k, at in path(self.links.get(ds, []), start, end))
        except Unsupported:
            return False

    def home(self, ds: str, node) -> str:
        """The one table whose rows a formula is worked out on."""
        ids = self.wb.datasources[ds].table_ids
        if len(ids) == 1:
            return ids[0]
        used = self.hosted(ds, self.node_tables(ds, node))
        if len(used) == 1 and "" not in used:
            return next(iter(used))
        if not used and ds in self.base:
            return self.base[ds]
        raise F.FormulaError("one row of the formula reads fields from several related tables" if used
                             else "it is not clear which related table the formula belongs to")

    def free(self, ds: str, node) -> bool:
        """True if a formula has one value for the whole sheet: it reads parameters at most."""
        for n in F.walk(node):
            if isinstance(n, F.Lod) or isinstance(n, F.Given) or (isinstance(n, F.Call) and (F.is_table_calc(n) or n.name == "RANDOM")):
                return False
            if isinstance(n, F.Ref) and not self.is_param(n):
                t = self.tree(ds, n.name) if n.ds in (None, ds) else None
                if t is None or not self.free(ds, t):
                    return False
        return True

    def is_zero(self, ds: str, node) -> bool:
        while isinstance(node, F.Ref) and not self.is_param(node):
            node = self.tree(ds, node.name)
        return isinstance(node, F.Lit) and node.type in ("integer", "real") and node.value == 0

    def lod(self, ds: str, node):
        """The level-of-detail expression a formula consists of, or None if it is something else."""
        while isinstance(node, F.Ref) and not self.is_param(node) and node.ds in (None, ds):
            node = self.tree(ds, node.name)
        return node if isinstance(node, F.Lod) else None

    def on_sheet(self, ds: str, node) -> bool:
        """True if a formula holds a table calculation, so its value depends on the sheet that shows it."""
        for n in F.walk(node):
            if isinstance(n, F.Call) and F.is_table_calc(n):
                return True
            if isinstance(n, F.Ref) and not self.is_param(n) and n.ds in (None, ds):
                t = self.tree(ds, n.name)
                if t is not None and self.on_sheet(ds, t):
                    return True
        return False

    def typed_parts(self, ds: str, node, inside: bool = False) -> None:
        """Raise if one of the table calculations in a formula has no rule."""
        if isinstance(node, F.Call) and F.is_table_calc(node):
            if inside:
                raise F.FormulaError("a table calculation inside another one")
            arg = typed_part(node)[1]
            return self.typed_parts(ds, arg, True) if arg is not None else None
        if isinstance(node, F.Ref) and not self.is_param(node) and node.ds in (None, ds):
            t = self.tree(ds, node.name)
            return self.typed_parts(ds, t, inside) if t is not None else None
        for c in F.children(node):
            self.typed_parts(ds, c, inside)

    def fills_empty(self, ds: str, n) -> bool:
        """True if a total can have a value where there are no rows, as ZN(SUM([Sales])) does."""
        if isinstance(n, (F.If, F.Lod)) or (isinstance(n, F.Call) and n.name in ("ZN", "IFNULL", "ISNULL", "IIF")):
            return True
        if isinstance(n, F.Call) and F.is_aggregate(n):
            return False
        if isinstance(n, F.Ref) and not self.is_param(n):
            t = self.tree(ds, n.name)
            return t is not None and self.fills_empty(ds, t)
        return any(self.fills_empty(ds, c) for c in F.children(n))

    def holds_lod(self, ds: str, node) -> bool:
        for n in F.walk(node):
            if isinstance(n, F.Lod):
                return True
            if isinstance(n, F.Ref) and not self.is_param(n) and n.ds in (None, ds):
                t = self.tree(ds, n.name)
                if t is not None and self.holds_lod(ds, t):
                    return True
        return False

    def sheet_lods(self, ds: str, node) -> list:
        """The INCLUDE and EXCLUDE expressions in a formula. Their result depends on the fields of the sheet."""
        out = []
        for n in F.walk(node):
            if isinstance(n, F.Lod) and n.kind in ("INCLUDE", "EXCLUDE"):
                out.append(n)
            if isinstance(n, F.Ref) and not self.is_param(n) and n.ds in (None, ds):
                t = self.tree(ds, n.name)
                out += self.sheet_lods(ds, t) if t is not None else []
        return out

    def counted_once(self, ds: str, node):
        """How often a total counts a formula that holds FIXED results, or no field at all.

        None: once for each row, as any other formula. This is so when a field of the row itself takes part.
        (keys, formula): once for each value of the keys, because the formula holds nothing but FIXED results.
        A constant in a source of several related tables belongs to none of them, and counts once.
        Both were read off published Tableau dashboards, see docs/DECISIONS.md.
        """
        constant = not self.holds_lod(ds, node)
        if constant and (len(self.wb.datasources[ds].table_ids) < 2 or not self.free(ds, node)):
            return None
        lods, own = [], []

        def open_up(n):
            """The same formula down to its FIXED parts, without references to other formulas."""
            if isinstance(n, F.Lod):
                lods.append(n)
                return n
            if isinstance(n, F.Ref) and not self.is_param(n):
                t = self.tree(ds, n.name) if n.ds in (None, ds) else None
                if t is None:
                    own.append(n)
                return n if t is None else open_up(t)
            return F.rebuild(n, open_up)
        whole = open_up(node)
        if len({n.kind if n.kind in ("INCLUDE", "EXCLUDE") else "FIXED" for n in lods}) > 1:
            raise F.FormulaError("a total of a formula that mixes FIXED, INCLUDE or EXCLUDE")
        # An EXCLUDE result is the same on a whole mark, so it counts once there.
        keys = {frozenset(n.dims): n.dims for n in lods if n.dims and n.kind != "EXCLUDE"}
        fixed_on = [{d.name for d in dims if isinstance(d, F.Ref)} for dims in keys] or [set()]
        if any(n.name not in names for n in own for names in fixed_on):
            return None
        if own:
            raise F.FormulaError("a total of a formula that mixes a FIXED result with the field it is fixed on")
        if len(keys) > 1:
            raise F.FormulaError("a total of a formula that mixes FIXED results of different fields")
        return next(iter(keys.values()), ()), whole

    def week_start(self, ds: str, typed=None) -> int:
        """First day of the week: 0 for Sunday, 1 for Monday. typed: the day a formula names itself."""
        day = self.wb.datasources[ds].week_start or "sunday"
        if typed is not None:
            day = typed.value.lower() if isinstance(typed, F.Lit) and typed.type == "string" else "a changing day"
        if day not in ("sunday", "monday"):
            raise F.FormulaError(f"weeks that start on {day}")
        return ("sunday", "monday").index(day)

    def is_param(self, ref: F.Ref) -> bool:
        return ref.ds == "Parameters"

    def _refs(self, ds: str, node):
        for n in F.walk(node):
            if isinstance(n, F.Ref):
                if n.ds not in (None, ds, "Parameters"):
                    raise F.FormulaError("the formula mixes two data sources (a blend)")
                yield n

    def blends(self, ds: str, node) -> bool:
        """True if a formula reads another data source, directly or through another formula."""
        for n in F.walk(node):
            if isinstance(n, F.Ref) and n.ds != "Parameters":
                if n.ds not in (None, ds):
                    return True
                t = self.tree(ds, n.name)
                if t is not None and self.blends(ds, t):
                    return True
        return False

    def node_uses_param(self, ds: str, node) -> bool:
        return any(self.is_param(r) or self.uses_param(ds, r.name) for r in self._refs(ds, node))

    def _uses_param(self, ds: str, name: str) -> bool:
        t = self.tree(ds, name)
        return t is not None and self.node_uses_param(ds, t)

    def one_value(self, ds: str, node) -> bool:
        """True if a formula gives the same value on every row, because it reads only parameters or totals of all rows."""
        if isinstance(node, F.Lod):
            return node.kind == "FIXED" and not node.dims or node.kind == "TABLE"
        if isinstance(node, F.Ref) and not self.is_param(node):
            t = self.tree(ds, node.name) if node.ds in (None, ds) else None
            return t is not None and self.one_value(ds, t)
        if isinstance(node, F.Call) and (node.name == "RANDOM" or F.is_aggregate(node) or F.is_table_calc(node)):
            return False
        return all(self.one_value(ds, c) for c in F.children(node))

    def node_is_agg(self, ds: str, node) -> bool:
        if isinstance(node, F.Lod):
            return False
        if isinstance(node, F.Call) and (F.is_aggregate(node) or F.is_table_calc(node)):
            return True
        if isinstance(node, F.Ref):
            return not self.is_param(node) and self.is_agg(ds, node.name)
        return any(self.node_is_agg(ds, c) for c in F.children(node))

    def _is_agg(self, ds: str, name: str) -> bool:
        t = self.tree(ds, name)
        return t is not None and self.node_is_agg(ds, t)

    def type(self, ds: str, n) -> str:
        if isinstance(n, (F.Lit, F.Given)):
            return n.type
        if isinstance(n, F.Ref):
            if self.is_param(n):
                return self.wb.parameters[n.name].datatype
            return self.column(ds, n.name).datatype
        if isinstance(n, F.Un):
            return "boolean" if n.op == "NOT" else self.type(ds, n.arg)
        if isinstance(n, F.In):
            return "boolean"
        if isinstance(n, F.Lod):
            return self.type(ds, n.expr)
        if isinstance(n, F.If):
            kinds = [self.type(ds, v) for _, v in n.branches]
            if n.other is not None:
                kinds.append(self.type(ds, n.other))
            kinds = [k for k in kinds if k != "null"] or ["null"]
            return "real" if set(kinds) == NUMERIC else kinds[0]
        if isinstance(n, F.Bin):
            if n.op in ("AND", "OR", "=", "!=", "<", "<=", ">", ">="):
                return "boolean"
            a, b = self.type(ds, n.left), self.type(ds, n.right)
            if "string" in (a, b):
                return "string"
            for d in ("datetime", "date"):
                if d in (a, b):
                    return "real" if n.op == "-" and a[:4] == b[:4] else d
            return "integer" if a == b == "integer" and n.op in "+-*%" else "real"
        if isinstance(n, F.Call):
            if n.name in STRING_FUNCS:
                return "string"
            if n.name in BOOL_FUNCS:
                return "boolean"
            if n.name in INT_FUNCS:
                return "integer"
            if n.name in ("DATE", "TODAY", "MAKEDATE"):
                return "date"
            if n.name in ("DATETIME", "NOW", "DATEPARSE", "DATEADD", "DATETRUNC", "MAKEDATETIME"):
                return "datetime"
            if n.name == "IIF":
                return self.type(ds, n.args[1])
            if n.name in FIRST_ARG and n.args:
                return self.type(ds, n.args[0])
        return "real"


def whole_number(n) -> int:
    if isinstance(n, F.Un) and n.op == "-":
        return -whole_number(n.arg)
    if isinstance(n, F.Lit) and n.type == "integer":
        return n.value
    raise F.FormulaError("a table calculation whose window is not made of plain numbers")


DATE_WORDS = ("year", "quarter", "month", "week", "day", "weekday", "hour", "minute", "second")
RANKS = {"RANK": "Competition", "RANK_DENSE": "Dense", "RANK_MODIFIED": "ModifiedCompetition", "RANK_UNIQUE": "Unique"}


def rank_style(call) -> str:
    args = call.args
    way = args[1].value.lower() if len(args) == 2 and isinstance(args[1], F.Lit) else "desc" if len(args) == 1 else ""
    if way not in ("asc", "desc"):
        raise F.FormulaError("a rank whose direction is not asc or desc")
    return f"{RANKS[call.name]},{'Ascending' if way == 'asc' else 'Descending'}"


def typed_calc(c, tree) -> tuple | None:
    """A formula that is one table calculation: (what it does, the number it works on). None if it is more than that."""
    if isinstance(tree, F.Call) and not any(isinstance(n, F.Call) and F.is_table_calc(n) for a in tree.args for n in F.walk(a)):
        name, args = tree.name, tree.args
        if name in RANKS and args:
            return replace(c, kind="Rank", rank=rank_style(tree)), args[0]
        if name == "RUNNING_SUM" and len(args) == 1 and isinstance(args[0], F.Call) and args[0].name in ("SUM", "COUNT"):
            return replace(c, kind="CumTotal"), args[0]
        if name in ("WINDOW_SUM", "WINDOW_AVG", "WINDOW_MIN", "WINDOW_MAX") and len(args) == 3 and not any(isinstance(a, F.Call) for a in args[1:]):
            a, z = whole_number(args[1]), whole_number(args[2])
            if a <= 0 <= z:
                return replace(c, kind="WindowTotal", fn=name[7:].title(), window=(a, z)), args[0]
    return None


def typed_part(call) -> tuple:
    """A table calculation inside a longer formula: (what it does, the number it works on, how many rows away).

    For a window that is not the whole list, the last part is (first row, last row), with None for the end of the list.
    """
    name, args = call.name, call.args
    if name in ("INDEX", "SIZE", "FIRST", "LAST") and not args:
        return name, None, 0
    if name == "LOOKUP" and len(args) == 2:
        return name, args[0], whole_number(args[1])
    if name in RANKS and args:
        rank_style(call)
        return "RANK", args[0], 0
    if name == "TOTAL" and len(args) == 1:
        return name, args[0], 0
    if name in ("WINDOW_SUM", "WINDOW_AVG", "WINDOW_MIN", "WINDOW_MAX", "WINDOW_COUNT"):
        if len(args) == 1:
            return name, args[0], 0
        if len(args) == 3:
            a = None if args[1] == F.Call("FIRST", ()) else whole_number(args[1])
            z = None if args[2] == F.Call("LAST", ()) else whole_number(args[2])
            if (a or 0) <= 0 <= (z or 0):
                return name, args[0], 0 if a is z is None else (a, z)
    if name in ("RUNNING_SUM", "RUNNING_AVG", "RUNNING_MIN", "RUNNING_MAX", "RUNNING_COUNT") and len(args) == 1:
        return "WINDOW_" + name[8:], args[0], (None, 0)
    raise F.FormulaError(f"{name} is used in a way that has no rule yet")
