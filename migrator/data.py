"""Read table data out of Tableau's binary Hyper files.

Hyper is a closed format. It is read only through Tableau's own Hyper API, so
values are exactly what Tableau holds. The original is copied first because the
engine opens files for writing.
"""

from __future__ import annotations

import datetime as dt
import decimal
import shutil
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from tableauhyperapi import Connection, HyperException, HyperProcess, Inserter, Persistence, TableDefinition, Telemetry, TypeTag

KINDS = {
    TypeTag.BOOL: "boolean", TypeTag.SMALL_INT: "integer", TypeTag.INT: "integer",
    TypeTag.BIG_INT: "integer", TypeTag.OID: "integer", TypeTag.DOUBLE: "real",
    TypeTag.NUMERIC: "real", TypeTag.TEXT: "string", TypeTag.VARCHAR: "string",
    TypeTag.CHAR: "string", TypeTag.JSON: "string", TypeTag.DATE: "date",
    TypeTag.TIMESTAMP: "datetime", TypeTag.TIMESTAMP_TZ: "datetime",
}


@dataclass
class Table:
    columns: list[tuple[str, str]]  # (name in the file, kind)
    rows: list[list] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


@contextmanager
def engine(log_dir: Path):
    log_dir.mkdir(parents=True, exist_ok=True)
    with HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU,
                      parameters={"log_dir": str(log_dir)}) as hyper:
        yield hyper


class HyperFile:
    """One open extract. Also runs SQL, to work out the numbers Tableau shows."""

    def __init__(self, hyper, path: Path, work: Path):
        work.mkdir(parents=True, exist_ok=True)
        copy = work / f"{len(list(work.glob('*.hyper')))}_{path.name}"
        shutil.copyfile(path, copy)
        copy.chmod(0o600)
        self.conn = Connection(hyper.endpoint, str(copy))
        self.made: list[str] = []
        self.lent: dict = {}
        names = [t for s in self.conn.catalog.get_schema_names()
                 for t in self.conn.catalog.get_table_names(s)]
        self.names = names
        self.tables = {"": names[0]} if len(names) == 1 else {}  # related table id -> table

    def add_column(self, home: str, name: str, sql: str) -> None:
        """Add a worked-out column. Only the copy is changed."""
        new = f'"public".{quote(f"with key {len(self.made)}")}'
        self.made.append(new)
        self.conn.execute_command(f"CREATE TABLE {new} AS SELECT *, {sql} AS {quote(name)} FROM {self.tables[home]} AS {quote(home)}")
        self.tables[home] = new

    def keep(self, condition: str) -> None:
        """Drop rows a data source filter removes. Only the copy is changed."""
        self.conn.execute_command(f"DELETE FROM {self.tables['']} WHERE ({condition}) IS NOT TRUE")

    def read(self, home: str = "") -> Table:
        columns = self.conn.execute_query(f"SELECT * FROM {self.tables[home]} LIMIT 0")
        d = columns.schema
        columns.close()
        keep, skipped = [], []
        for c in d.columns:
            kind = KINDS.get(c.type.tag)
            (keep if kind else skipped).append((c.name.unescaped, kind) if kind else c.name.unescaped)
        names = ", ".join(quote(n) for n, _ in keep)
        rows = [[plain(v) for v in r] for r in
                self.conn.execute_list_query(f"SELECT {names} FROM {self.tables[home]}")]
        return Table(keep, rows, skipped)

    def query(self, sql: str) -> list[list]:
        return [[plain(v) for v in r] for r in self.conn.execute_list_query(sql)]

    def runs(self, sql: str) -> bool:
        """True if Hyper accepts a query."""
        try:
            self.query(sql)
            return True
        except HyperException:
            return False

    def borrow(self, other: HyperFile, sql: str) -> str:
        """Copy the answer of a query on another file into a temporary table here."""
        key = (id(other), sql)
        if key not in self.lent:
            with other.conn.execute_query(sql) as answer:
                columns = [TableDefinition.Column(c.name, c.type) for c in answer.schema.columns]
                rows = [list(r) for r in answer]
            made = TableDefinition(f"borrowed {len(self.lent)}", columns, Persistence.TEMPORARY)
            self.conn.catalog.create_table(made)
            with Inserter(self.conn, made) as into:
                into.add_rows(rows)
                into.execute()
            self.lent[key] = str(made.table_name)
        return self.lent[key]

    def close(self) -> None:
        self.conn.close()


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def plain(v):
    """Hyper value to a JSON-safe value that keeps full precision."""
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if v == v and abs(v) != float("inf") else None
    if isinstance(v, decimal.Decimal):
        return float(v)
    if hasattr(v, "to_datetime"):
        return v.to_datetime().isoformat(timespec="microseconds")
    if hasattr(v, "to_date"):
        return v.to_date().isoformat()
    if isinstance(v, dt.datetime):
        return v.isoformat(timespec="microseconds")
    if isinstance(v, dt.date):
        return v.isoformat()
    return str(v)
