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
    Connection, CreateMode, Inserter, NULLABLE, SqlType, TableDefinition, TableName,
)

from . import package
from .data import quote
from .model import DataSource, Issue, Workbook
from .to_dax import Unsupported

SQL_TYPES = {"string": SqlType.text, "integer": SqlType.big_int, "real": SqlType.double,
             "boolean": SqlType.bool, "date": SqlType.date, "datetime": SqlType.timestamp}
EXCEL, TEXT = {"excel-direct"}, {"textscan"}
JOINS = {"inner": "INNER", "left": "LEFT", "right": "RIGHT", "full": "FULL OUTER"}
DATE_FORMS = {"en_US": ["%m/%d/%Y", "%m/%d/%y"], "en_GB": ["%d/%m/%Y", "%d/%m/%y"]}
BAD = object()


def build(ds: DataSource, wb: Workbook, hyper, target: Path) -> Path:
    """Read every table of a source into one Hyper file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with Connection(hyper.endpoint, str(target), CreateMode.CREATE_AND_REPLACE) as conn:
        for home in ds.table_ids:
            relation = ds.related[home].relation if home else ds.relation
            if relation is None:
                raise Unsupported("the workbook does not say which file it reads")
            source = Loader(ds, wb, conn, target.stem).sql(relation)
            cols = [c for c in ds.columns.values() if c.parent and c.table == home]
            if not cols:
                raise Unsupported("the workbook does not list its columns")
            picked = ", ".join(f"{quote(c.parent)}.{quote(c.remote)} AS {quote(c.name)}" for c in cols)
            name = str(TableName("Extract", home or "Extract"))
            conn.catalog.create_schema_if_not_exists("Extract")
            conn.execute_command(f"CREATE TABLE {name} AS SELECT {picked} FROM {source}")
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
        conn.catalog.create_schema_if_not_exists("raw")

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
        raise Unsupported({"union": "it stacks several files (a union)", "text": "it uses a custom SQL query"}.get(
            kind, f"it is built with a step of type '{kind}'"))

    def test(self, e) -> str:
        kids = e.findall("expression")
        if e.get("op") == "AND" and kids:
            return "(" + " AND ".join(self.test(k) for k in kids) + ")"
        if e.get("op") == "=" and len(kids) == 2:
            return " = ".join(self.test(k) for k in kids)
        m = re.fullmatch(r"\[((?:[^\]]|\]\])+)\]\.\[((?:[^\]]|\]\])+)\]", e.get("op") or "")
        if m and not kids:
            return ".".join(quote(x.replace("]]", "]")) for x in m.groups())
        raise Unsupported("its tables are joined by a formula")

    def load(self, r) -> str:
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
        file = settings.get("filename", "")
        if kind in TEXT and settings.get("directory"):
            file = settings["directory"].rstrip("/\\") + "/" + file
        path = package.locate(self.wb.root, file)
        short = file.replace("\\", "/").rsplit("/", 1)[-1]
        if path is None:
            raise Unsupported(f"its file {short} is missing. Put it next to the workbook, or save the workbook as .twbx")
        if kind in EXCEL:
            if settings.get("cleaning") == "yes":
                raise Unsupported("it uses Tableau's Data Interpreter")
            rows, dates = excel_rows(path, r.get("table") or "", layout.get("gridOrigin") or ""), []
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
        return self.insert(r.get("name"), columns, rows, dates, short)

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
    """Rows from the header down. Tableau records where the table starts."""
    m = re.fullmatch(r"\[?'?(.+?)\$'?([A-Z]+\d+:[A-Z]+\d+)?\]?", table)
    if not m or m.group(2):
        raise Unsupported("it reads a named range of an Excel sheet")
    start = re.match(r"([A-Z]+)(\d+):([A-Z]+)(\d+)", grid)
    first_col, first_row = (number(start.group(1)), int(start.group(2))) if start else (1, 1)
    kind = package.identify(path)
    if kind == "zip":
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        sheet = next((s for s in book.worksheets if same_sheet(s.title, m.group(1))), None)
        if sheet is None:
            raise Unsupported(f"{path.name} has no sheet '{m.group(1)}'")
        sheet.reset_dimensions()
        return (list(r) for r in sheet.iter_rows(min_row=first_row, min_col=first_col, values_only=True))
    import xlrd
    try:
        book = xlrd.open_workbook(str(path))
    except xlrd.XLRDError as e:
        raise Unsupported(f"{path.name} is not a readable Excel file") from e
    sheet = next((s for s in book.sheets() if same_sheet(s.name, m.group(1))), None)
    if sheet is None:
        raise Unsupported(f"{path.name} has no sheet '{m.group(1)}'")
    return ([old_cell(c, book.datemode) for c in sheet.row(i)[first_col - 1:]] for i in range(first_row - 1, sheet.nrows))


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
