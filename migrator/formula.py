"""Parse Tableau calculation text into a small tree.

A strict parser is what keeps conversion honest: a formula is either fully
understood or it raises, so nothing is ever half-translated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


class FormulaError(Exception):
    pass


@dataclass(frozen=True)
class Lit:
    value: object
    type: str  # string, integer, real, boolean, date, datetime, null


@dataclass(frozen=True)
class Ref:
    name: str
    ds: str | None = None


@dataclass(frozen=True)
class Un:
    op: str  # NOT, -
    arg: object


@dataclass(frozen=True)
class Bin:
    op: str  # + - * / % ^ = != < <= > >= AND OR
    left: object
    right: object


@dataclass(frozen=True)
class Call:
    name: str
    args: tuple


@dataclass(frozen=True)
class If:
    branches: tuple  # ((condition, value), ...)
    other: object | None


@dataclass(frozen=True)
class In:
    arg: object
    values: tuple


@dataclass(frozen=True)
class Given:
    """A number already worked out elsewhere, such as one from a blended data source."""

    dax: str
    sql: str
    type: str
    home: str = ""  # related table whose rows decide where it shows


@dataclass(frozen=True)
class Lod:
    kind: str  # FIXED, INCLUDE, EXCLUDE, TABLE
    dims: tuple
    expr: object


def all_of(tests):
    """One formula that is true when all of them are."""
    out = tests[0]
    for x in tests[1:]:
        out = Bin("AND", out, x)
    return out


TOKEN = re.compile(r"""
    (?P<space>\s+|//[^\n]*|/\*.*?\*/)
  | (?P<num>\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)
  | (?P<str>"(?:[^"]|"")*"|'(?:[^']|'')*')
  | (?P<date>\#[^#]+\#)
  | (?P<field>\[(?:[^\]]|\]\])+\])
  | (?P<word>[A-Za-z_][A-Za-z_0-9]*)
  | (?P<op><=|>=|<>|!=|==|[-+*/%^=<>(){},.:])
""", re.X | re.S)
KEYWORDS = {"IF", "THEN", "ELSEIF", "ELSE", "END", "CASE", "WHEN", "AND", "OR", "NOT", "IN", "TRUE", "FALSE", "NULL"}


def tokens(text: str) -> list[tuple[str, str]]:
    out, pos = [], 0
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            raise FormulaError(f"unexpected character {text[pos]!r} at position {pos}")
        pos = m.end()
        kind = m.lastgroup
        if kind == "space":
            continue
        value = m.group()
        if kind == "word" and value.upper() in KEYWORDS:
            kind, value = "key", value.upper()
        out.append((kind, value))
    out.append(("end", ""))
    return out


def parse(text: str):
    p = _Parser(tokens(text))
    node = p.or_()
    if p.kind != "end":
        raise FormulaError(f"unexpected {p.value!r}")
    return node


class _Parser:
    def __init__(self, toks):
        self.toks, self.i = toks, 0

    @property
    def kind(self):
        return self.toks[self.i][0]

    @property
    def value(self):
        return self.toks[self.i][1]

    def take(self, *values) -> str | None:
        if self.kind in ("key", "op") and self.value in values:
            self.i += 1
            return self.toks[self.i - 1][1]
        return None

    def need(self, value: str) -> None:
        if not self.take(value):
            raise FormulaError(f"expected {value} but found {self.value or 'the end'!r}")

    def or_(self):
        n = self.and_()
        while self.take("OR"):
            n = Bin("OR", n, self.and_())
        return n

    def and_(self):
        n = self.not_()
        while self.take("AND"):
            n = Bin("AND", n, self.not_())
        return n

    def not_(self):
        if self.take("NOT"):
            return Un("NOT", self.not_())
        return self.compare()

    def compare(self):
        n = self.add()
        while True:
            if op := self.take("=", "==", "!=", "<>", "<", "<=", ">", ">="):
                n = Bin({"==": "=", "<>": "!="}.get(op, op), n, self.add())
            elif self.take("IN"):
                self.need("(")
                vals = [self.or_()]
                while self.take(","):
                    vals.append(self.or_())
                self.need(")")
                n = In(n, tuple(vals))
            else:
                return n

    def add(self):
        n = self.mul()
        while op := self.take("+", "-"):
            n = Bin(op, n, self.mul())
        return n

    def mul(self):
        n = self.unary()
        while op := self.take("*", "/", "%"):
            n = Bin(op, n, self.unary())
        return n

    def unary(self):
        if self.take("-"):
            return Un("-", self.unary())
        if self.take("+"):
            return self.unary()
        n = self.atom()
        if self.take("^"):
            n = Bin("^", n, self.unary())
        return n

    def atom(self):
        kind, value = self.kind, self.value
        if kind == "num":
            self.i += 1
            if re.fullmatch(r"\d+", value):
                return Lit(int(value), "integer")
            return Lit(float(value), "real")
        if kind == "str":
            self.i += 1
            q = value[0]
            return Lit(value[1:-1].replace(q + q, q), "string")
        if kind == "date":
            self.i += 1
            body = value[1:-1].strip()
            m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?", body)
            if not m:
                raise FormulaError(f"date {value} is not in year-month-day form")
            parts = tuple(int(x or 0) for x in m.groups())
            return Lit(parts, "datetime" if m.group(4) else "date")
        if kind == "field":
            self.i += 1
            name = value[1:-1].replace("]]", "]")
            if self.kind == "op" and self.value == ".":
                self.i += 1
                if self.kind != "field":
                    raise FormulaError("expected a field after '.'")
                second = self.value[1:-1].replace("]]", "]")
                self.i += 1
                if name == "__tableau_internal_object_id__":
                    return Ref(name + "].[" + second)
                return Ref(second, name)
            return Ref(name)
        if kind == "word":
            self.i += 1
            if not (self.kind == "op" and self.value == "("):
                return Ref(value)  # Tableau accepts a one-word field name without brackets
            self.need("(")
            args = []
            if not self.take(")"):
                args.append(self.or_())
                while self.take(","):
                    args.append(self.or_())
                self.need(")")
            if value.upper() == "NULLIF" and len(args) == 2:  # empty if both are equal, else the first
                return If(((Bin("=", *args), Lit(None, "null")),), args[0])
            return Call(value.upper(), tuple(args))
        if self.take("("):
            n = self.or_()
            self.need(")")
            return n
        if self.take("TRUE"):
            return Lit(True, "boolean")
        if self.take("FALSE"):
            return Lit(False, "boolean")
        if self.take("NULL"):
            return Lit(None, "null")
        if self.take("IF"):
            return self.if_()
        if self.take("CASE"):
            subject = self.or_()
            branches, other = [], None
            while self.take("WHEN"):
                test = self.or_()
                self.need("THEN")
                branches.append((Bin("=", subject, test), self.or_()))
            if self.take("ELSE"):
                other = self.or_()
            self.need("END")
            if not branches:
                raise FormulaError("CASE has no WHEN")
            return If(tuple(branches), other)
        if self.take("{"):
            return self.lod()
        raise FormulaError(f"unexpected {value or 'end of formula'!r}")

    def if_(self):
        cond = self.or_()
        self.need("THEN")
        branches, other = [(cond, self.or_())], None
        while True:
            if self.take("ELSEIF"):
                cond = self.or_()
                self.need("THEN")
                branches.append((cond, self.or_()))
            elif self.take("ELSE"):
                other = self.or_()
            else:
                self.need("END")
                return If(tuple(branches), other)

    def lod(self):
        kind, dims = "TABLE", []
        if self.kind == "word" and self.value.upper() in ("FIXED", "INCLUDE", "EXCLUDE"):
            kind = self.value.upper()
            self.i += 1
            while not self.take(":"):
                dims.append(self.or_())
                self.take(",")
        expr = self.or_()
        self.need("}")
        return Lod(kind, tuple(dims), expr)


AGGREGATES = {"SUM", "AVG", "MIN", "MAX", "COUNT", "COUNTD", "MEDIAN", "STDEV", "STDEVP",
              "VAR", "VARP", "ATTR", "PERCENTILE", "CORR", "COVAR", "COVARP", "COLLECT"}
TABLE_CALCS = {"FIRST", "LAST", "INDEX", "SIZE", "LOOKUP", "PREVIOUS_VALUE", "TOTAL", "RANK",
               "RANK_DENSE", "RANK_MODIFIED", "RANK_PERCENTILE", "RANK_UNIQUE"}


def is_aggregate(call: Call) -> bool:
    return call.name in AGGREGATES and not (call.name in ("MIN", "MAX") and len(call.args) == 2)


def is_table_calc(call: Call) -> bool:
    return call.name in TABLE_CALCS or call.name.startswith(("WINDOW_", "RUNNING_", "SCRIPT_", "MODEL_"))


def children(n) -> list:
    if isinstance(n, Un):
        return [n.arg]
    if isinstance(n, Bin):
        return [n.left, n.right]
    if isinstance(n, Call):
        return list(n.args)
    if isinstance(n, If):
        return [x for b in n.branches for x in b] + ([n.other] if n.other is not None else [])
    if isinstance(n, In):
        return [n.arg, *n.values]
    if isinstance(n, Lod):
        return [*n.dims, n.expr]
    return []


def rebuild(n, change):
    """The same node with each of its parts replaced."""
    if isinstance(n, Un):
        return Un(n.op, change(n.arg))
    if isinstance(n, Bin):
        return Bin(n.op, change(n.left), change(n.right))
    if isinstance(n, Call):
        return Call(n.name, tuple(change(a) for a in n.args))
    if isinstance(n, If):
        return If(tuple((change(c), change(v)) for c, v in n.branches), None if n.other is None else change(n.other))
    if isinstance(n, In):
        return In(change(n.arg), tuple(change(v) for v in n.values))
    return n


def walk(n):
    yield n
    for c in children(n):
        yield from walk(c)
