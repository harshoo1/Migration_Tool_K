"""Run one migration from start to finish, reporting each step as it happens."""

from __future__ import annotations

import csv
import json
import math
import re
import shutil
import uuid
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path
from typing import Callable

from . import check, claude_bridge, data, links, package, totals, workbook
from . import files as files_reader
from . import formula as F
from .fields import Fields
from .model import Issue
from .package import InputProblem
from .report import Report
from .semantic import Model, data_issues
from .sheets import SheetConverter, condition
from .summary import write_summary
from .to_dax import Unsupported
from .to_sql import TODAY, ToSql

Emit = Callable[..., None]
STEPS = ["Find the workbook", "Read the workbook", "Read the data", "Convert the formulas",
         "Convert the sheets", "Work out expected numbers", "Write the Power BI project", "Check the files"]


CASES = 10  # other parameter values tried for each parameter


class Cancelled(Exception):
    pass


def safe_name(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if len(name) > 60:  # Windows limits how long a full path can be
        name = name[:60].rsplit(" ", 1)[0]
    return name or "report"


def new_folder(out: Path, name: str) -> Path:
    """Never write into an existing folder: earlier results stay untouched."""
    target, n = out / name, 2
    while target.exists():
        target, n = out / f"{name} ({n})", n + 1
    target.mkdir(parents=True)
    return target


def dump(path: Path, body) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def run(source: str, out: str, emit: Emit, use_claude: bool = True, cancelled=lambda: False) -> list[dict]:
    """Migrate every workbook found. Returns one result per workbook."""
    if not out.strip():
        raise InputProblem("Choose a folder for the results.")
    out_dir = Path(out.strip()).expanduser()
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise InputProblem(f"The results folder cannot be used: {e}.") from e
    emit(step=0, message="Looking for Tableau files")
    download_dir = out_dir / "_downloads"
    books = package.find_workbooks(source, download_dir)
    emit(message=f"Found {len(books)} workbook{'s' if len(books) > 1 else ''}")
    results = []
    for n, b in enumerate(books):
        emit(workbook=b.stem, index=n + 1, total=len(books))
        try:
            results.append(migrate(b, out_dir, emit, use_claude, cancelled))
        except InputProblem as e:
            if len(books) == 1:
                raise
            emit(level="error", message=f"{b.name} was skipped: {e}")
            results.append({"name": b.stem, "error": str(e)})
    return results


def migrate(book: Path, out_dir: Path, emit: Emit, use_claude: bool, cancelled) -> dict:
    def step(n: int, message: str) -> None:
        if cancelled():
            raise Cancelled
        emit(step=n, message=message)

    name = safe_name(book.stem)
    target = new_folder(out_dir, name)
    work = target / "_work"
    work.mkdir()

    step(1, f"Reading {book.name}")
    twb, root = package.unpack(book, work)
    wb = workbook.read(twb, root, name)
    emit(message=f"Found data sources: {len(wb.datasources)}, sheets: {len(wb.worksheets)}, dashboards: {len(wb.dashboards)}")
    dump(work / "workbook.json", {**asdict(replace(wb, worksheets=[replace(w, names={}, defined={}) for w in wb.worksheets])), "root": str(root)})

    step(2, "Opening Tableau's data files")
    tables: dict = {}
    files: dict = {}
    found: dict = {}
    with data.engine(work / "logs") as hyper:
        try:
            for ds in wb.datasources.values():
                step(2, f"Reading {ds.caption}")
                found[ds.id] = read_source(ds, wb, hyper, work, tables, files)
                for home in ds.table_ids:
                    if tables[(ds.id, home)]:
                        where = f"{ds.caption}, {ds.related[home].caption}" if home else ds.caption
                        emit(message=f"{where}: {len(tables[(ds.id, home)].rows):,} rows")
            wb.issues += data_issues(wb, tables)

            step(3, "Converting formulas to DAX")
            claude = claude_bridge.find() if use_claude else None
            helper = claude_bridge.helper(claude, work, emit, cancelled) if claude else None
            model = Model(wb, tables, helper, found)
            model.convert_all()
            by_rule = sum(f.status not in ("manual", "claude") for f in model.formulas)
            emit(message=f"{by_rule} of {len(model.formulas)} formulas converted by rule")

            step(4, "Converting sheets to visuals")
            converter = SheetConverter(model)
            visuals = {}
            for ws in wb.worksheets:
                v = converter.convert(ws)
                visuals[ws.name] = v
                emit(message=f"{ws.name}: {v.type}" + ("" if v.status != "manual" else " (needs work by hand)"))

            step(5, "Working out the numbers Tableau shows")
            expected = expected_numbers(visuals, converter, wb, files, target / "checks", emit)

            step(6, "Writing the Power BI project")
            bim = model.build()
            for file, (cols, rows) in model.external.items():
                write_csv(target / "data" / file, [c for c, _ in cols], rows)
                wb.issues.append(Issue("check", file, "This table is too large to pack into the report. Set the DataFolder parameter in Power BI to the data folder."))
            data_lines, data_wrong, data_query = totals.compare(model, files, target / "data")
            emit(message=f"Rows and totals match Tableau's data for {sum(x['matches'] for x in data_lines)} of {len(data_lines)} tables")
        finally:
            for f in files.values():
                f.close()

    dump(target / "checks" / "_data_totals.json", data_lines)
    (target / "checks" / "_data_totals.dax").write_text(data_query, encoding="utf-8")
    report_dir, model_dir = target / f"{name}.Report", target / f"{name}.SemanticModel"
    report = Report(wb, model, visuals, report_dir)
    pages = report.build()
    written = project_files(name, bim, pages)
    for path, body in written.items():
        dump(target / path, body)

    step(7, "Checking every file and formula")
    problems = [p for path, body in written.items() if not path.endswith("model.bim")
                for p in check.check_file(path, body)]
    problems += data_wrong + check.check_model(bim) + check.check_report_fields(pages, bim)
    emit(message="All files and formulas passed" if not problems else f"{len(problems)} problems found")
    result = write_summary(target, wb, model, visuals, expected, problems, len(written), data_lines)
    shutil.rmtree(work / "hyper", ignore_errors=True)
    emit(level="done", message=f"Finished {name}", result=result)
    return result


def open_data(ds, wb, hyper, work: Path) -> data.HyperFile:
    """Open the extract, or build the same thing from the Excel or CSV file."""
    if ds.extract_file:
        path = package.locate(wb.root, ds.extract_file)
        kind = package.identify(path) if path else None
        if kind == "hyper":
            return data.HyperFile(hyper, path, work / "hyper")
        short = Path(ds.extract_file.replace(chr(92), "/")).name
        why = (f"The data file {short} is missing." if path is None else
               "This extract uses Tableau's old .tde format. Open the workbook in a Tableau version that still reads .tde files, refresh the extract, and save it again."
               if kind == "tde" else f"The data file {short} is damaged or not a Tableau extract.")
        raise Unsupported(why)
    n = len(list((work / "hyper").glob("*.hyper")))
    return data.HyperFile(hyper, files_reader.build(ds, wb, hyper, work / "hyper" / f"source{n}.hyper"), work / "hyper")


def read_source(ds, wb, hyper, work: Path, tables: dict, files: dict) -> list:
    """Read every table of a source. Returns the checked relations between them."""
    tables.update({(ds.id, home): None for home in ds.table_ids})
    try:
        f = open_data(ds, wb, hyper, work)
    except Unsupported as e:
        why = str(e)
        if not ds.extract_file:
            why = f"This source was not read: {why}."
        wb.issues.append(Issue("manual", ds.caption, f"{why} The table is created empty."))
        return []
    files[ds.id] = f
    if ds.related:
        by_name = {str(t.name.unescaped): t for t in f.names}
        for home, t in ds.related.items():
            stored = workbook.bare("[" + (t.stored or "").rsplit("].[", 1)[-1].strip("[]") + "]")
            if stored not in by_name:
                wb.issues.append(Issue("manual", ds.caption, f"The extract has no table for {t.caption}. The table is created empty."))
                return []
            f.tables[home] = by_name[stored]
    elif len(f.names) != 1:
        wb.issues.append(Issue("manual", ds.caption, f"The extract holds {len(f.names)} tables and the workbook does not say how they are related."))
        return []
    fields = Fields(wb)
    for flt in ds.filters:
        if flt.kind == "all":
            continue
        col = flt.field.column
        try:
            if ds.related:
                raise Unsupported("it filters related tables")
            if flt.kind == "unsupported" or fields.uses_param(ds.id, col):
                raise Unsupported(flt.detail or "it reads a parameter")
            whole = SheetConverter.tree(flt.field)
            node = condition(whole, flt, fields.type(ds.id, whole))
            f.keep(ToSql(fields, ds.id).sql(node))
            wb.issues.append(Issue("info", ds.caption, f"The data source filter on [{fields.column(ds.id, col).caption}] was applied to the data."))
        except (Unsupported, F.FormulaError) as e:
            wb.issues.append(Issue("manual", ds.caption, f"The data source filter on [{col}] was not converted: {e}."))
            ds.problem = ds.problem or "a data source filter was not converted"
    found = links.prepare(ds, wb, f, fields) if ds.related and not ds.problem else []
    if ds.problem:
        wb.issues.append(Issue("manual", ds.caption, f"Its sheets are marked not converted because {ds.problem}."))
    for home in ds.table_ids:
        tables[(ds.id, home)] = f.read(home)
    return found


def expected_numbers(visuals, converter, wb, files, folder: Path, emit) -> dict[str, int]:
    """Ask Tableau's own engine for each sheet's numbers and save them."""
    done, index = {}, []

    def save(v, conv, case: str) -> bool:
        ds = next((ws.datasources for ws in wb.worksheets if ws.name == v.sheet), [])
        source = next((files[i] for i in ds if i in files), None)
        if source is None:
            v.sql_problem = v.sql_problem or "the data is missing"
            return False
        try:
            def fill(sql, file):
                return re.sub(r"\{(?:table|fixed):([^}]*)\}", lambda m: str(file.tables[m.group(1)]), sql)
            for test, wrong in v.must_hold:
                if source.query(fill(test, source)) != [[True]]:
                    v.manual(wrong)
            if v.status == "manual":
                v.sql_problem = v.sql_problem or "the sheet is not fully converted"
            if v.status == "manual" or not v.sql:
                v.sql_problem = v.sql_problem or "there is no expected-value rule for it"
                return False

            def numbers(sql):
                sql = fill(sql, source)
                for n, (other, q) in enumerate(v.blends):
                    sql = sql.replace(f"{{blend:{n}}}", source.borrow(files[other], fill(q, files[other])))
                return source.query(sql)
            rows = numbers(v.sql)
            if v.context_sql and not same_rows(rows, numbers(v.context_sql)):
                visuals[v.sheet].manual("Tableau applies its context filter before a FIXED formula. That gives other numbers here, and a category depends on it.")
                v.late = True
                v.sql_problem = "the sheet is not fully converted"
                return False
        except Exception as e:  # the engine rejected the query: report it, keep going
            v.sql_problem = str(e).split("\n")[0][:200]
            if v.must_hold:
                v.manual("A condition this sheet depends on could not be tested in the data.")
            return False
        file = safe_name(v.sheet) if not case else f"cases/{safe_name(v.sheet)[:40]} {len(index)}"
        write_csv(folder / f"{file}.expected.csv", [f.label.strip() or "Text" for f in v.fields()], rows)
        (folder / f"{file}.dax").write_text(conv.check_query(v), encoding="utf-8")
        index.append({"id": f"sheet{len(index)}", "sheet": v.sheet, "case": case, "file": file,
                      "columns": [{"label": f.label, "measure": f.measure, "text_list": f.text_list} for f in v.fields()],
                      "day": str(date.today()) if TODAY in v.sql else "",
                      "row_shown": any(f.kind in ("true", "total") for f in v.filters)})
        for x in v.ref_lines:
            if x.total:  # the number a reference line stands at
                alone = replace(v, type="card", roles={"Y": [x.value]}, ref_lines=[])
                file = f"cases/{safe_name(v.sheet)[:40]} {len(index)}"
                write_csv(folder / f"{file}.expected.csv", [x.label], numbers(x.sql))
                (folder / f"{file}.dax").write_text(conv.check_query(alone), encoding="utf-8")
                index.append({**index[-1], "id": f"sheet{len(index)}", "case": ", ".join(filter(None, [case, f"{x.total} line"])), "file": file,
                              "columns": [{"label": x.label, "measure": True, "text_list": False}]})
        if v.colour_check:
            file = f"cases/{safe_name(v.sheet)[:40]} {len(index)}"
            write_csv(folder / f"{file}.expected.csv", [f.label.strip() or "Text" for f in v.colour_check.fields()], numbers(v.colour_check.sql))
            (folder / f"{file}.dax").write_text(conv.check_query(v.colour_check), encoding="utf-8")
            index.append({"id": f"sheet{len(index)}", "sheet": v.sheet, "case": ", ".join(filter(None, [case, "colours"])), "file": file,
                          "columns": [{"label": f.label, "measure": f.measure, "text_list": f.text_list} for f in v.colour_check.fields()],
                          "day": str(date.today()) if TODAY in v.sql else "", "row_shown": any(f.kind in ("true", "total") for f in v.filters)})
        if not case:
            done[v.sheet] = len(rows)
        return True

    late = set()
    for ws in wb.worksheets:
        v = visuals[ws.name]
        if not save(v, converter, "") and v.late:
            late.add(ws.name)
            visuals[ws.name] = converter.convert(ws, late=True)
            save(visuals[ws.name], converter, "")
    # One saved parameter value proves little, so try a few others from its list.
    for p in wb.parameters.values():
        others = [m for m in p.members if m != p.value] if p.domain == "list" else []
        for value in dict.fromkeys(others[len(others) * k // CASES] for k in range(CASES) if others):
            conv = SheetConverter(converter.m, {p.name: value})
            for ws in wb.worksheets:
                v = visuals[ws.name]
                if v.sheet in done:
                    other = conv.convert(ws, late=ws.name in late)
                    if other.sql != v.sql:  # the sheet depends on this parameter
                        save(other, conv, f"{p.caption} = {value}")
    dump(folder / "_index.json", index)
    emit(message=f"Expected numbers saved for {len(done)} of {len(visuals)} sheets")
    return done


def same_rows(a, b) -> bool:
    """Equal, apart from the last digits of a sum that was added up in another order."""
    def same(x, y):
        return math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-9) if isinstance(x, float) and isinstance(y, float) else x == y
    return len(a) == len(b) and all(same(x, y) for r, s in zip(a, b) for x, y in zip(r, s))


def write_csv(path: Path, header, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows([["\\N" if v is None else repr(v) if isinstance(v, float) else v for v in r] for r in rows])


def project_files(name: str, bim: dict, pages: dict) -> dict[str, dict]:
    site = check.SITE + "fabric/"

    def platform(kind: str) -> dict:
        return {"$schema": site + "gitIntegration/platformProperties/2.0.0/schema.json",
                "metadata": {"type": kind, "displayName": name},
                "config": {"version": "2.0", "logicalId": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{kind}/{name}"))}}
    return {
        f"{name}.pbip": {"$schema": site + "pbip/pbipProperties/1.0.0/schema.json", "version": "1.0",
                         "artifacts": [{"report": {"path": f"{name}.Report"}}],
                         "settings": {"enableAutoRecovery": True}},
        f"{name}.SemanticModel/.platform": platform("SemanticModel"),
        f"{name}.SemanticModel/definition.pbism": {
            "$schema": site + "item/semanticModel/definitionProperties/1.0.0/schema.json", "version": "4.0", "settings": {}},
        f"{name}.SemanticModel/model.bim": bim,
        f"{name}.Report/.platform": platform("Report"),
        f"{name}.Report/definition.pbir": {
            "$schema": site + "item/report/definitionProperties/2.0.0/schema.json", "version": "4.0",
            "datasetReference": {"byPath": {"path": f"../{name}.SemanticModel"}}},
        **{f"{name}.Report/definition/{p}": b for p, b in pages.items()},
    }
