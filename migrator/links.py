"""Related tables: check how their rows match, and build Power BI relationships.

Tableau keeps related tables apart and joins them only for the fields a sheet
uses, so a measure is never counted twice. Power BI does the same when the
relationship filters both ways. The two differ on rows without a match, so
matches are counted in the data instead of trusting the workbook's settings.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from . import formula as F
from .data import quote
from .fields import Fields
from .model import DataSource, Issue, Relation, Workbook
from .to_dax import Unsupported
from .to_sql import ToSql


@dataclass(frozen=True)
class Made:
    """A key column added to the data because no single column could be used."""

    table: str
    column: str


@dataclass
class Link:
    left: str
    right: str
    left_key: str | Made
    right_key: str | Made
    left_unique: bool
    right_unique: bool
    left_lost: int  # rows on the left with no match on the right
    right_lost: int
    left_sql: str
    right_sql: str
    made: list[Made] = field(default_factory=list)

    def step(self, start: str) -> tuple[bool, int]:
        """Going from start to the other table: (is it the single-row side, rows without a match)."""
        return (self.right_unique, self.left_lost) if start == self.left else (self.left_unique, self.right_lost)

    def other(self, start: str) -> str:
        return self.right if start == self.left else self.left

    def tmsl(self, model, ds: str) -> list[dict]:
        def end(table, key):
            return model.names.table(ds, table), key.column if isinstance(key, Made) else model.names.columns[(ds, key)]
        many, one = end(self.left, self.left_key), end(self.right, self.right_key)
        if self.left_unique and not self.right_unique:
            many, one = one, many
        r = {"name": str(uuid.uuid5(uuid.NAMESPACE_URL, "/".join(many + one))),
             "fromTable": many[0], "fromColumn": many[1], "toTable": one[0], "toColumn": one[1],
             "crossFilteringBehavior": "bothDirections"}
        if self.left_unique and self.right_unique:
            r["fromCardinality"] = "one"
        elif not self.left_unique and not self.right_unique:
            r["toCardinality"] = "many"
        return [r]


def prepare(ds: DataSource, wb: Workbook, file, fields: Fields) -> list[Link]:
    """Measure every relation of a data source. May add key columns to the copy of the data."""
    links = []
    for n, r in enumerate(ds.relations):
        try:
            links.append(one_link(ds, r, file, ToSql(fields, ds.id), fields, n + 1))
        except (Unsupported, F.FormulaError) as e:
            ds.problem = f"the relationship between {ds.related[r.left].caption} and {ds.related[r.right].caption} was not converted: {e}"
            break
        k = links[-1]
        names = f"{ds.related[r.left].caption} and {ds.related[r.right].caption}"
        if r.all_match and (k.left_lost or k.right_lost):
            wb.issues.append(Issue("check", ds.caption, f"The workbook says every row matches between {names}, but {k.left_lost + k.right_lost:,} rows do not. Tableau may leave those rows out."))
        if (r.left_unique and not k.left_unique) or (r.right_unique and not k.right_unique):
            wb.issues.append(Issue("check", ds.caption, f"The workbook says the key between {names} is unique, but it repeats in the data. Tableau may count some rows twice."))
    return links


def one_link(ds, r: Relation, file, sql: ToSql, fields: Fields, n: int) -> Link:
    sides = []
    for home, at in ((r.left, 0), (r.right, 1)):
        nodes = [F.parse(p[at]) for p in r.pairs]
        for node in nodes:
            if fields.node_uses_param(ds.id, node):
                raise Unsupported("it reads a parameter")
            if not isinstance(node, F.Lit) and fields.home(ds.id, node) != home:
                raise Unsupported("its key belongs to another table")
        sides.append((home, nodes))
    for a, b in zip(sides[0][1], sides[1][1]):
        if fields.type(ds.id, a) != fields.type(ds.id, b):
            raise Unsupported("the two keys have different types")

    def source(home):
        return f"{file.tables[home]} AS {quote(home)}"

    def one(query):
        return file.query(query)[0][0]

    keys = [sql.sql(nodes[0]) for _, nodes in sides]
    plain = len(r.pairs) == 1 and all(isinstance(x[0], F.Ref) and not fields.column(ds.id, x[0].name).is_calc for _, x in sides)
    if plain and any(one(f"SELECT count(*) FROM {source(h)} WHERE {k} IS NULL") for (h, _), k in zip(sides, keys)):
        plain = False  # Power BI refuses empty keys
    # A key made of text. Empty keys get a mark that differs on each side, so they never match.
    made = []
    if not plain:
        keys = []
        for mark, (home, nodes) in zip("LR", sides):
            whole = " || chr(31) || ".join(f"cast({sql.sql(x)} as text)" for x in nodes)
            m = Made(home, f"Relationship key {n}")
            file.add_column(home, m.column, f"coalesce({whole}, chr(31) || '{mark}')")
            made.append(m)
            keys.append(f"{quote(home)}.{quote(m.column)}")
    (left, _), (right, _) = sides
    a, b = keys
    if not plain or fields.type(ds.id, sides[0][1][0]) == "string":
        if not file.runs(f"SELECT 1 FROM {source(left)}, {source(right)} WHERE {a} = {b} LIMIT 0"):
            # The two tables compare text by different rules. Compare letter by letter instead.
            # The check below refuses keys for which that would make a difference.
            a, b = f'({a} COLLATE "binary")', f'({b} COLLATE "binary")'
        both = f"SELECT {a} AS k FROM {source(left)} UNION ALL SELECT {b} FROM {source(right)}"
        exact, loose = file.query(f"SELECT count(distinct k), count(distinct lower(rtrim(k))) FROM ({both}) AS u")[0]
        if exact != loose:
            raise Unsupported("some keys differ only by upper or lower case or by spaces at the end, which Power BI treats as equal")

    def unique(home, k):
        return one(f"SELECT count(*) = count(distinct {k}) FROM {source(home)}")

    def lost(home, k, other, ok):
        return one(f"SELECT count(*) FROM {source(home)} WHERE NOT EXISTS (SELECT 1 FROM {source(other)} WHERE {ok} = {k})")
    refs = made or [x[0].name for _, x in sides]
    return Link(left, right, refs[0], refs[1], unique(left, a), unique(right, b),
                lost(left, a, right, b), lost(right, b, left, a), a, b, made)


def path(links: list[Link], start: str, end: str) -> list[tuple[Link, str]]:
    """The relations to follow from one table to another, with the table each step starts at."""
    todo, seen = [(start, [])], {start}
    while todo:
        at, steps = todo.pop()
        if at == end:
            return steps
        for k in links:
            if at in (k.left, k.right) and k.other(at) not in seen:
                seen.add(k.other(at))
                todo.append((k.other(at), steps + [(k, at)]))
    raise Unsupported("two of its tables are not related")


def keeps_rows(links, measured: str, by: str) -> bool:
    """True if rows without a match still show, under blank, as they do in Tableau.

    Power BI adds that blank only on the single-row side of a relationship.
    """
    steps = [k.step(at) for k, at in path(links, measured, by)]
    return all(not lost or all(one for one, _ in steps[i:]) for i, (_, lost) in enumerate(steps))


def only_matches(links, counted: str, by: str) -> bool:
    """True if counting rows of one table shows only values that have a match."""
    return all(not (one and lost) for one, lost in (k.step(at) for k, at in path(links, counted, by)))


def joined(links, file_table, start: str, others, first: str, how: str) -> str:
    """FROM clause that joins the tables needed, starting from one of them."""
    out, have = first, {start}
    for o in others:
        for k, at in path(links, start, o):
            to = k.other(at)
            if to not in have:
                have.add(to)
                out += f" {how} JOIN {file_table(to)} AS {quote(to)} ON {k.left_sql} = {k.right_sql}"
    return out
