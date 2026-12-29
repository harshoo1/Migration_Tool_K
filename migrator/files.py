"""Read the Excel and CSV files behind a data source that has no extract.

The rows go into a Hyper file laid out like Tableau's own extract, so every
later step works the same way. Column types come from the workbook. Anything
that no longer fits what the workbook recorded stops the read.
"""

from __future__ import annotations

import csv
import datetime as dt
import re
import shutil
import tempfile
from pathlib import Path

from tableauhyperapi import (
    Connection, CreateMode, HyperException, Inserter, NULLABLE, SqlType, TableDefinition, TableName,
)

from . import package
from .data import quote
from .model import DataSource, Issue, Workbook
from .to_dax import Unsupported

SQL_TYPES = {"string": SqlType.text, "integer": SqlType.big_int, "real": SqlType.double,
             "boolean": SqlType.bool, "date": SqlType.date, "datetime": SqlType.timestamp}
SQL_NAMES = {"string": "TEXT", "integer": "BIGINT", "real": "DOUBLE PRECISION", "boolean": "BOOLEAN", "date": "DATE", "datetime": "TIMESTAMP"}
EXCEL, TEXT = {"excel-direct"}, {"textscan"}
JOINS = {"inner": "INNER", "left": "LEFT", "right": "RIGHT", "full": "FULL OUTER"}
DATE_FORMS = {"en_US": ["%m/%d/%Y", "%m/%d/%y"], "en_GB": ["%d/%m/%Y", "%d/%m/%y"]}
PART = r"\[((?:[^\]]|\]\])+)\]"
BAD = object()


def build(ds: DataSource, wb: Workbook, hyper, target: Path) -> Path:
    """Read every table of a source into one Hyper file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with Connection(hyper.endpoint, str(target), CreateMode.CREATE_AND_REPLACE) as conn:
        for home in ds.table_ids:
            relation = ds.related[home].relation if home else ds.relation
            if relation is None:
                raise Unsupported("the workbook does not say which file it reads")
            loader = Loader(ds, wb, conn, target.stem)
            source = loader.sql(relation)
            cols = [c for c in ds.columns.values() if c.parent and c.table == home]
            if not cols:
                raise Unsupported("the workbook does not list its columns")
            # A column whose values are unknown is left out, so only the sheets that use it stop.
            cols = [c for c in cols if (c.parent, c.remote) not in loader.unknown]
            picked = ", ".join(f"{loader.field(c.parent, c.remote)} AS {quote(c.name)}" for c in cols)
            name = str(TableName("Extract", home or "Extract"))
            conn.catalog.create_schema_if_not_exists("Extract")
            try:
                conn.execute_command(f"CREATE TABLE {name} AS SELECT {picked} FROM {source}")
            except HyperException as e:  # such as a join of a number with a text
                raise Unsupported(f"its tables could not be combined ({str(e).splitlines()[0]})") from e
            if home:
                ds.related[home].stored = f"[Extract].[{home}]"
        conn.execute_command("DROP SCHEMA \"raw\" CASCADE")
    for c in ds.columns.values():
        if c.parent:
            c.remote = c.name
    return target


class Loader:
    def __init__(self, ds: DataSource, wb: Workbook, conn, database: str):
        self.ds, self.wb, self.conn, self.database = ds, wb, conn, database
        self.made: dict[tuple[str, str], str] = {}  # columns made by a pivot or a merge -> their SQL
        self.types: dict[tuple[str, str], str] = {}  # (table, column) -> its type
        self.unknown: set[tuple[str, str]] = set()
        self.sheets: dict[str, str] = {}  # table -> the name of its Excel sheet, empty if Tableau writes it differently
        conn.catalog.create_schema_if_not_exists("raw")

    def field(self, table: str, column: str) -> str:
        if (table, column) in self.unknown:
            raise Unsupported(f"it uses the field '{column}' of a union, whose values this tool does not know")
        return self.made.get((table, column)) or f"{quote(table)}.{quote(column)}"

    def make(self, table: str, column: str, kind: str, sql: str) -> None:
        if (table, column) in self.types:
            raise Unsupported(f"two of its steps make a column '{column}'")
        self.types[(table, column)] = kind
        self.made[(table, column)] = sql

    def sql(self, r) -> str:
        """FROM clause for a table or a join of tables."""
        kind = r.get("type")
        if kind == "table":
            return f"{self.load(r)} AS {quote(r.get('name'))}"
        if kind == "join" and r.get("join") in JOINS:
            sides = r.findall("relation")
            test = r.find("clause/expression")
            if len(sides) == 2 and test is not None:
                return f"({self.sql(sides[0])} {JOINS[r.get('join')]} JOIN {self.sql(sides[1])} ON {self.test(test)})"
        if kind in ("union", "pivot", "project"):
            return getattr(self, kind)(r)
        extract = "and has no extract. In Tableau, create an extract and save as .twbx"
        raise Unsupported({"batch-union": f"it stacks all files that fit a name pattern (a wildcard union) {extract}",
                           "text": f"it uses a custom SQL query {extract}"}.get(kind, f"it is built with a step of type '{kind}'"))

    def union(self, r) -> str:
        """Stacked tables. Columns are matched by name, whatever the case; a table without the column gives empty values."""
        name, parts = r.get("name"), r.findall("relation")
        columns = [(c.get("name"), c.get("datatype")) for c in r.findall("columns/column")]
        kinds = {self.ds.files.get(p.get("connection") or "", {}).get("class", "") for p in parts}
        if r.get("all") != "true" or not parts or not columns or any(p.get("type") != "table" for p in parts):
            raise Unsupported("it stacks files in a way this tool does not know")
        if len(kinds) != 1 or not kinds <= EXCEL | TEXT:
            raise Unsupported("it stacks tables that are not all Excel sheets or all text files")
        excel = kinds == EXCEL
        wanted = {n.casefold(): t for n, t in columns}
        if len(wanted) < len(columns):
            raise Unsupported("two columns of its stacked tables differ only in capital letters")
        sources = [self.load(p, {c.get("name") for c in p.findall("columns/column")
                                 if (c.get("datatype"), wanted.get(c.get("name").casefold())) == ("integer", "string")}) for p in parts]
        selects = [[] for _ in parts]
        used = [set() for _ in parts]
        for column, kind in columns:
            if kind not in SQL_TYPES:
                raise Unsupported(f"column '{column}' has the type '{kind}'")
            has = [next((c for c in p.findall("columns/column") if c.get("name").casefold() == column.casefold()), None) for p in parts]
            self.types[(name, column)] = kind
            made = all(c is None for c in has)
            if made and not (column == "Sheet" and excel and all(self.sheets[p.get("name")] for p in parts)
                             or column == "Table Name" and not excel):
                # Path, the table name of Excel sheets, and sheets whose name Tableau rewrote: what they hold is not documented.
                self.unknown.add((name, column))
                continue
            for i, (p, c) in enumerate(zip(parts, has)):
                if made:
                    value = literal(self.sheets[p.get("name")] if excel else file_name(p.get("table") or "", ""))
                elif c is None:
                    value = f"CAST(NULL AS {SQL_NAMES[kind]})"
                else:
                    used[i].add(c.get("name"))
                    value = self.widen(quote(c.get("name")), c.get("datatype"), kind, column)
                selects[i].append(f"{value} AS {quote(column)}")
        for p, seen in zip(parts, used):
            lost = {c.get("name") for c in p.findall("columns/column")} - seen
            if lost:
                raise Unsupported(f"the workbook does not say where column '{min(lost)}' goes when its tables are stacked")
        rows = " UNION ALL ".join(f"SELECT {', '.join(s)} FROM {source}" for source, s in zip(sources, selects))
        return f"({rows}) AS {quote(name)}"

    def widen(self, value: str, have: str, want: str, column: str) -> str:
        if have == want:
            return value
        if (have, want) == ("integer", "string"):  # read as text, see load
            return value
        if (have, want) == ("integer", "real"):
            return f"CAST({value} AS DOUBLE PRECISION)"
        raise Unsupported(f"column '{column}' is {have} in one place and {want} in another")

    def pivot(self, r) -> str:
        """Columns turned into rows: one row for each pivoted column, empty values included."""
        name, tag, groups = r.get("name"), r.find("tag"), r.findall("groups/group")
        inner = r.findall("relation")
        labels = [] if tag is None else [bare(v.get("name")) for v in tag.findall("value")]
        kinds = {c.get("name"): c.get("datatype") for c in r.findall("columns/column")}
        if len(inner) != 1 or not labels or not groups or any(len(g.findall("field")) != len(labels) for g in groups):
            raise Unsupported("its pivot is stored in a way this tool does not know")
        source = self.sql(inner[0])
        step = f"{quote(name + ' step')}(\"n\")"
        def pick(values):
            return f"CASE {quote(name + ' step')}.\"n\" " + " ".join(f"WHEN {i} THEN {v}" for i, v in enumerate(values)) + " END"
        for g in groups:
            values = []
            for f in g.findall("field"):
                table, column = self.reference(f.get("name"))
                values.append(self.widen(self.field(table, column), self.types.get((table, column)), kinds.get(g.get("name")), column))
            self.make(name, g.get("name"), kinds[g.get("name")], pick(values))
        self.make(name, tag.get("name"), "string", pick([literal(x) for x in labels]))
        return f"({source} CROSS JOIN (VALUES {', '.join(f'({i})' for i in range(len(labels)))}) AS {step})"

    def project(self, r) -> str:
        """Fields of a union that were merged into one: the first value that is not empty."""
        inner, merged = r.findall("relation"), []
        for c in r.findall("columns/column"):
            if c.get("datatype") or c.get("project-type", "coalesce") != "coalesce":
                raise Unsupported("one of its merged fields was changed afterwards")
            if c.get("project-type"):
                merged.append(c.get("name"))
        bindings = {b.get("name"): b.get("expression") for b in r.findall("bindings/binding")}
        if len(inner) != 1 or not merged or set(merged) != set(bindings):
            raise Unsupported("it is built with a step of type 'project'")
        source = self.sql(inner[0])
        for target, formula in bindings.items():
            names = re.findall(rf"IF NOT ISNULL\(({PART}\.{PART})\)", formula)
            fields = [n[0] for n in names]
            if " ".join(formula.split()) != " ".join([f"{'ELSE' if i else ''}IF NOT ISNULL({f}) THEN {f}" for i, f in enumerate(fields)] + ["ELSE NULL END"]):
                raise Unsupported("two of its fields are merged by a formula")
            refs = [self.reference(f) for f in fields]
            kinds = {self.types.get(x) for x in refs}
            if len(kinds) != 1 or None in kinds:
                raise Unsupported("it merges fields of different types")
            self.make(*self.reference(target), kinds.pop(), f"COALESCE({', '.join(self.field(*x) for x in refs)})")
        return source

    def reference(self, text: str) -> tuple[str, str]:
        m = re.fullmatch(rf"{PART}\.{PART}", text or "")
        if not m:
            raise Unsupported("one of its steps names a column in a way this tool does not know")
        return tuple(x.replace("]]", "]") for x in m.groups())

    def test(self, e) -> str:
        kids = e.findall("expression")
        if e.get("op") == "AND" and kids:
            return "(" + " AND ".join(self.test(k) for k in kids) + ")"
        if e.get("op") == "=" and len(kids) == 2:
            return " = ".join(self.test(k) for k in kids)
        if not kids and re.fullmatch(rf"{PART}\.{PART}", e.get("op") or ""):
            return self.field(*self.reference(e.get("op")))
        raise Unsupported("its tables are joined by a formula")

    def load(self, r, as_text=frozenset()) -> str:
        """Read one file. Whole numbers in the columns `as_text` are kept as text."""
        settings = self.ds.files.get(r.get("connection") or "", {})
        kind = settings.get("class", "")
        layout = r.find("columns")
        if kind == "hyper":
            return self.extract(r, settings)
        if kind not in EXCEL | TEXT:
            raise Unsupported(f"it connects live ({kind or 'unknown'}) and has no extract. In Tableau, create an extract and save as .twbx")
        if layout is None or not layout.findall("column"):
            raise Unsupported("the workbook does not list the columns of its file")
        columns = [(c.get("name"), c.get("datatype")) for c in layout.findall("column")]
        for name, t in columns:
            if t not in SQL_TYPES:
                raise Unsupported(f"column '{name}' has the type '{t}'")
            self.types[(r.get("name"), name)] = t
        file = settings.get("filename", "")
        if kind in TEXT:  # one connection serves every text file of its folder
            file = file_name(r.get("table") or "", file)
        if kind in TEXT and settings.get("directory"):
            file = settings["directory"].rstrip("/\\") + "/" + file
        path = package.locate(self.wb.root, file)
        short = file.replace("\\", "/").rsplit("/", 1)[-1]
        if path is None:
            raise Unsupported(f"its file {short} is missing. Put it next to the workbook, or save the workbook as .twbx")
        if kind in EXCEL:
            if settings.get("cleaning") == "yes":
                raise Unsupported("it uses Tableau's Data Interpreter")
            (title, rows), dates = excel_rows(path, r.get("table") or "", layout.get("gridOrigin") or ""), []
            self.sheets[r.get("name")] = title if sheet_name(r.get("table") or "") == title else ""
        else:
            rows, dates = text_rows(path, layout), DATE_FORMS.get(layout.get("locale"), [])
        if layout.get("header", "yes") == "yes":
            head = next(rows, [])
            for i, (name, _) in enumerate(columns):
                seen = str(head[i]).strip() if i < len(head) and head[i] is not None else ""
                # Tableau makes up names for empty and repeated headings.
                if seen and " ".join(seen.split()) != " ".join(name.split()) and not name.startswith(seen):
                    raise Unsupported(f"{short} has changed: column {i + 1} is '{seen}' and the workbook expects '{name}'")
            if len(head) < len(columns):
                raise Unsupported(f"{short} has changed: it has {len(head)} columns and the workbook expects {len(columns)}")
        columns = [(name, "string" if name in as_text else t) for name, t in columns]
        table = self.insert(r.get("name"), columns, rows, dates, short)
        for name in as_text:
            # "007" would be 7 for Tableau, which reads the column as numbers first.
            if self.conn.execute_scalar_query(f"SELECT COUNT(*) FROM {table} WHERE {quote(name)} IS NOT NULL AND NOT ({quote(name)} ~ '^(0|-?[1-9][0-9]*)$')"):
                raise Unsupported(f"column '{name}' of {short} holds numbers written in an unusual way, and is text in another table")
        return table

    def extract(self, r, settings) -> str:
        """A table of a Tableau data file that the workbook reads directly, without an extract of its own."""
        file = settings.get("dbname", "")
        short = file.replace("\\", "/").rsplit("/", 1)[-1]
        path = package.locate(self.wb.root, file)
        parts = re.fullmatch(r"\[((?:[^\]]|\]\])+)\]\.\[((?:[^\]]|\]\])+)\]", r.get("table") or "")
        if path is None:
            raise Unsupported(f"its file {short} is missing. Put it next to the workbook, or save the workbook as .twbx")
        if package.identify(path) != "hyper" or parts is None:
            raise Unsupported(f"{short} is not a Tableau data file this tool can read")
        table = TableName("raw", r.get("name"))
        if self.conn.catalog.has_table(table):
            raise Unsupported("it reads the same table twice")
        with tempfile.TemporaryDirectory() as folder:  # a copy, because opening a data file can change it
            copy = shutil.copy(path, Path(folder) / "copy.hyper")
            self.conn.catalog.attach_database(copy, "packed")
            try:
                source = TableName("packed", *(x.replace("]]", "]") for x in parts.groups()))
                if not self.conn.catalog.has_table(source):
                    raise Unsupported(f"{short} has no table {r.get('table')}")
                # With two files open, names must say which one.
                self.conn.execute_command(f"CREATE TABLE {TableName(self.database, 'raw', r.get('name'))} AS SELECT * FROM {source}")
            finally:
                self.conn.catalog.detach_database("packed")
        return str(table)

    def insert(self, name: str, columns, rows, dates, short: str) -> str:
        table = TableName("raw", name)
        if self.conn.catalog.has_table(table):
            raise Unsupported("it reads the same table twice")
        shape = TableDefinition(table, [TableDefinition.Column(n, SQL_TYPES[t](), NULLABLE) for n, t in columns])
        self.conn.catalog.create_table(shape)
        bad = [0] * len(columns)
        good = [0] * len(columns)
        empty = 0
        with Inserter(self.conn, shape) as ins:
            for r in rows:
                out = []
                for i, (_, t) in enumerate(columns):
                    v = convert(r[i] if i < len(r) else None, t, dates)
                    if v is BAD:
                        bad[i] += 1
                        v = None
                    good[i] += v is not None
                    out.append(v)
                if all(v is None for v in out):
                    empty += 1  # kept only if real rows follow
                    continue
                for _ in range(empty):
                    ins.add_row([None] * len(columns))
                empty = 0
                ins.add_row(out)
            ins.execute()
        for (n, t), b, g in zip(columns, bad, good):
            if b and not g:
                raise Unsupported(f"column '{n}' of {short} could not be read as {t}")
            if b:
                self.wb.issues.append(Issue("check", self.ds.caption, f"{b:,} values in column '{n}' of {short} are not a valid {t} and were left empty."))
        return str(table)


def bare(name: str) -> str:
    return re.sub(rf"^{PART}$", r"\1", name or "").replace("]]", "]")


def literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def file_name(table: str, known: str) -> str:
    """The text file behind a table such as [sales#csv]. Tableau writes # for a dot."""
    name = bare(table)
    if not name or name == known.replace(".", "#"):
        return known
    return name if "." in name else name.replace("#", ".")


def sheet_name(table: str) -> str:
    m = re.fullmatch(r"\[?'?(.+?)\$'?([A-Z]+\d+:[A-Z]+\d+)?\]?", table)
    if not m or m.group(2):
        raise Unsupported("it reads a named range of an Excel sheet")
    return m.group(1).replace("''", "'")


def convert(v, kind: str, date_forms):
    """One cell as the type the workbook recorded, None if empty, BAD if it does not fit."""
    if v is None or v == "":
        return None
    if kind == "string":
        if isinstance(v, bool):
            return BAD
        if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
            return str(int(v))
        return v if isinstance(v, str) else str(v) if isinstance(v, (int, float)) else BAD
    if kind == "boolean":
        return v if isinstance(v, bool) else {"true": True, "false": False}.get(str(v).strip().lower(), BAD)
    if kind in ("integer", "real"):
        if isinstance(v, str):
            s = v.strip()
            if re.fullmatch(r"[-+]?\d{1,3}(,\d{3})+(\.\d+)?", s):
                s = s.replace(",", "")
            if not re.fullmatch(r"[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?", s):
                return BAD
            v = float(s) if kind == "real" or not re.fullmatch(r"[-+]?\d+", s) else int(s)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return BAD
        if kind == "real":
            return float(v)
        return int(v) if float(v).is_integer() else BAD
    if isinstance(v, str):
        v = parse_date(v.strip(), date_forms)
    if isinstance(v, dt.datetime):
        if kind == "datetime":
            return v
        return v.date() if v.time() == dt.time() else BAD
    if isinstance(v, dt.date):
        return v if kind == "date" else dt.datetime(v.year, v.month, v.day)
    return BAD


def parse_date(s: str, forms):
    for f in ["%Y-%m-%d", "%Y/%m/%d", "%d-%b-%Y", "%d %b %Y", "%d %B %Y", *forms]:
        for tail in ("", " %H:%M:%S", " %H:%M", "T%H:%M:%S"):
            try:
                return dt.datetime.strptime(s, f + tail)
            except ValueError:
                pass
    return BAD


def text_rows(path: Path, layout):
    locale = layout.get("locale") or "en_US"
    if not locale.startswith("en"):
        raise Unsupported(f"its text file uses the number and date style of '{locale}'")
    sep = {"\\t": "\t", "tab": "\t"}.get(layout.get("separator") or ",", layout.get("separator") or ",")
    code = layout.get("character-set") or "UTF-8"
    if len(sep) != 1:
        raise Unsupported(f"its text file is split by '{sep}'")
    try:
        text = path.read_bytes().decode("utf-8-sig" if code.upper() == "UTF-8" else code)
    except (UnicodeDecodeError, LookupError) as e:
        raise Unsupported(f"{path.name} is not in the text encoding the workbook expects ({code})") from e
    # Line ends inside quotes are kept; old Mac files end lines with \r alone.
    lines = re.findall(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$", text)
    return csv.reader(lines, delimiter=sep)


def excel_rows(path: Path, table: str, grid: str):
    """The name of the sheet, and its rows from the header down. Tableau records where the table starts."""
    wanted = sheet_name(table)
    start = re.match(r"([A-Z]+)(\d+):([A-Z]+)(\d+)", grid)
    first_col, first_row = (number(start.group(1)), int(start.group(2))) if start else (1, 1)
    kind = package.identify(path)
    if kind == "zip":
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        sheet = next((s for s in book.worksheets if same_sheet(s.title, wanted)), None)
        if sheet is None:
            raise Unsupported(f"{path.name} has no sheet '{wanted}'")
        sheet.reset_dimensions()
        return sheet.title, (list(r) for r in sheet.iter_rows(min_row=first_row, min_col=first_col, values_only=True))
    import xlrd
    try:
        book = xlrd.open_workbook(str(path))
    except xlrd.XLRDError as e:
        raise Unsupported(f"{path.name} is not a readable Excel file") from e
    sheet = next((s for s in book.sheets() if same_sheet(s.name, wanted)), None)
    if sheet is None:
        raise Unsupported(f"{path.name} has no sheet '{wanted}'")
    return sheet.name, ([old_cell(c, book.datemode) for c in sheet.row(i)[first_col - 1:]] for i in range(first_row - 1, sheet.nrows))


def same_sheet(title: str, wanted: str) -> bool:
    # Tableau writes some characters of a sheet name differently.
    return re.sub(r"[.!\[\]#'_]", "_", title) == re.sub(r"[.!\[\]#'_]", "_", wanted)


def old_cell(c, datemode):
    import xlrd
    if c.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
        return None
    if c.ctype == xlrd.XL_CELL_DATE:
        return xlrd.xldate_as_datetime(c.value, datemode)
    return bool(c.value) if c.ctype == xlrd.XL_CELL_BOOLEAN else c.value


def number(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n
