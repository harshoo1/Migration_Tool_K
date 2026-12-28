"""Prove the data survived the move: compare what was written with Tableau's data.

The written data is unpacked again and compared with rows and totals asked
straight from Tableau's engine, so a mistake in either step shows up.
"""

from __future__ import annotations

import base64
import csv
import json
import math
import re
import zlib
from pathlib import Path

from .data import quote
from .to_dax import quote_column, quote_table


def written_rows(m: str, folder: Path) -> list[list]:
    packed = re.search(r'Binary\.FromText\("([^"]*)"', m)
    if packed:
        return json.loads(zlib.decompress(base64.b64decode(packed.group(1)), -15))
    file = re.search(r'DataFolder & "\\([^"]+)"', m).group(1)
    csv.field_size_limit(1 << 30)
    with open(folder / file, newline="", encoding="utf-8") as f:
        return [[None if v == "\\N" else v for v in r] for r in csv.reader(f)][1:]


def compare(model, files: dict, folder: Path) -> tuple[list[dict], list[str], str]:
    """Return (one line per table, differences, a DAX query giving the same totals in Power BI)."""
    lines, wrong, queries = [], [], []
    for (ds, home), data in model.tables.items():
        file = files.get(ds)
        if data is None or file is None:
            continue
        table = model.names.table(ds, home)
        cols, m = model.stored[table]
        rows = written_rows(m, folder)
        asks = ["count(*)"]
        for name, kind in data.columns:
            asks.append(f"count({quote(name)})")
            asks.append(f"sum(cast({quote(name)} as double precision))" if kind in ("integer", "real") else
                        f"sum(length({quote(name)}))" if kind == "string" else f"cast(min({quote(name)}) as text)")
        want = file.query(f"SELECT {', '.join(asks)} FROM {file.tables[home]}")[0]
        bad = []
        if want[0] != len(rows):
            bad.append(f"{len(rows):,} rows written, {want[0]:,} in Tableau")
        for i, (name, kind) in enumerate(cols):
            got = [r[i] for r in rows if r[i] is not None]
            count, total = want[1 + 2 * i], want[2 + 2 * i]
            if len(got) != count:
                bad.append(f"{name}: {len(got):,} filled values written, {count:,} in Tableau")
            elif kind in ("integer", "real") and got and not math.isclose(math.fsum(map(float, got)), total, rel_tol=1e-9, abs_tol=1e-6):
                bad.append(f"{name}: total {math.fsum(map(float, got))!r} written, {total!r} in Tableau")
            elif kind == "string" and got and sum(map(len, got)) != total:
                bad.append(f"{name}: some text changed")
            elif kind in ("date", "datetime") and got and min(got)[:10] != total[:10]:
                bad.append(f"{name}: first date {min(got)} written, {total} in Tableau")
        wrong += [f"{table}: {b}" for b in bad]
        sums = [(n, want[2 + 2 * i]) for i, (n, k) in enumerate(cols) if k in ("integer", "real")]
        lines.append({"table": table, "rows": len(rows), "columns": len(cols), "matches": not bad,
                      "totals": {n: t for n, t in sums}})
        q = quote_table(table)
        parts = [f'"Rows", COUNTROWS({q})'] + [f'"{n.replace(chr(34), chr(34) * 2)}", SUM({q}{quote_column(n)})' for n, _ in sums]
        queries.append("EVALUATE\nROW(\n    " + ",\n    ".join(parts) + "\n)\n")
    return lines, wrong, "\n".join(queries)
