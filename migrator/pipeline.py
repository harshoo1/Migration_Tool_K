"""Run one migration from start to finish, reporting each step as it happens."""

from __future__ import annotations

import csv
import json
import re
import shutil
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from . import check, claude_bridge, data, package, workbook
from .model import Issue
from .package import InputProblem
from .report import Report
from .semantic import Model, data_issues
from .sheets import SheetConverter
from .summary import write_summary
from .to_sql import ToSql

Emit = Callable[..., None]
STEPS = ["Find the workbook", "Read the workbook", "Read the data", "Convert the formulas",
         "Convert the sheets", "Work out expected numbers", "Write the Power BI project", "Check the files"]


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
    dump(work / "workbook.json", {**asdict(wb), "root": str(root)})

    step(2, "Opening Tableau's data files")
    tables: dict = {}
    files: dict = {}
    with data.engine(work / "logs") as hyper:
        try:
            for ds in wb.datasources.values():
                step(2, f"Reading {ds.caption}")
                read_source(ds, wb, hyper, work, tables, files)
                if tables.get(ds.id):
                    emit(message=f"{ds.caption}: {len(tables[ds.id].rows):,} rows")
            wb.issues += data_issues(wb, tables)

            step(3, "Converting formulas to DAX")
            claude = claude_bridge.find() if use_claude else None
            helper = claude_bridge.helper(claude, work, emit, cancelled) if claude else None
            model = Model(wb, tables, helper)
            model.convert_all()
            by_rule = sum(f.status not in ("manual", "claude") for f in model.formulas)
            emit(message=f"{by_rule} of {len(model.formulas)} formulas converted by rule")

            step(4, "Converting sheets to visuals")
            converter = SheetConverter(model)
            visuals, queries = {}, {}
            for ws in wb.worksheets:
                v = converter.convert(ws)
                visuals[ws.name] = v
                if v.sql:
                    queries[ws.name] = converter.check_query(v)
                emit(message=f"{ws.name}: {v.type}" + ("" if v.status != "manual" else " (needs work by hand)"))

            step(5, "Working out the numbers Tableau shows")
            expected = expected_numbers(visuals, queries, wb, files, target / "checks", model, emit)
        finally:
            for f in files.values():
                f.close()

    step(6, "Writing the Power BI project")
    report_dir, model_dir = target / f"{name}.Report", target / f"{name}.SemanticModel"
    bim = model.build()
    for file, (cols, rows) in model.external.items():
        write_csv(target / "data" / file, [c for c, _ in cols], rows)
        wb.issues.append(Issue("check", file, "This table is too large to pack into the report. Set the DataFolder parameter in Power BI to the data folder."))
    report = Report(wb, model, visuals, report_dir)
    pages = report.build()
    written = project_files(name, bim, pages)
    for path, body in written.items():
        dump(target / path, body)

    step(7, "Checking every file and formula")
    problems = [p for path, body in written.items() if not path.endswith("model.bim")
                for p in check.check_file(path, body)]
    problems += check.check_model(bim) + check.check_report_fields(pages, bim)
    emit(message="All files and formulas passed" if not problems else f"{len(problems)} problems found")
    result = write_summary(target, wb, model, visuals, expected, problems, len(written))
    shutil.rmtree(work / "hyper", ignore_errors=True)
    emit(level="done", message=f"Finished {name}", result=result)
    return result


def read_source(ds, wb, hyper, work: Path, tables: dict, files: dict) -> None:
    if not ds.extract_file:
        wb.issues.append(Issue("manual", ds.caption, f"This source connects live ({ds.connection or 'unknown'}) and has no extract, so its table is empty. In Tableau, create an extract and save as .twbx."))
        tables[ds.id] = None
        return
    path = package.locate(wb.root, ds.extract_file)
    if path is None:
        wb.issues.append(Issue("manual", ds.caption, f"The data file {Path(ds.extract_file.replace(chr(92), '/')).name} is missing. The table is created empty."))
        tables[ds.id] = None
        return
    kind = package.identify(path)
    if kind != "hyper":
        wb.issues.append(Issue("manual", ds.caption, "This extract uses Tableau's old .tde format. Open the workbook in a Tableau version that still reads .tde files, refresh the extract, and save it again."
                               if kind == "tde" else f"The data file {path.name} is damaged or not a Tableau extract."))
        tables[ds.id] = None
        return
    from .fields import Fields
    from .sheets import condition
    from .to_dax import Unsupported
    from . import formula as F
    f = data.HyperFile(hyper, path, work / "hyper")
    files[ds.id] = f
    if len(f.tables) != 1:
        tables[ds.id] = None
        wb.issues.append(Issue("manual", ds.caption, f"The extract holds {len(f.tables)} tables. Only single-table extracts are converted so far."))
        return
    fields = Fields(wb)
    for flt in ds.filters:
        if flt.kind == "all":
            continue
        col = flt.field.column
        try:
            if flt.kind == "unsupported" or fields.uses_param(ds.id, col):
                raise Unsupported(flt.detail or "it reads a parameter")
            node = condition(F.Ref(col), flt, fields.type(ds.id, F.Ref(col)))
            f.keep(ToSql(fields, ds.id).sql(node))
            wb.issues.append(Issue("info", ds.caption, f"The data source filter on [{fields.column(ds.id, col).caption}] was applied to the data."))
        except (Unsupported, F.FormulaError) as e:
            wb.issues.append(Issue("manual", ds.caption, f"The data source filter on [{col}] was not converted: {e}."))
    tables[ds.id] = f.read()


def expected_numbers(visuals, queries, wb, files, folder: Path, model, emit) -> dict[str, int]:
    """Ask Tableau's own engine for each sheet's numbers and save them."""
    done = {}
    for v in visuals.values():
        ds = next((ws.datasources for ws in wb.worksheets if ws.name == v.sheet), [])
        source = next((f for i, f in files.items() if i in ds), None)
        if not v.sql or source is None:
            v.sql_problem = v.sql_problem or "the data is missing"
            continue
        try:
            rows = source.query(v.sql.replace("{table}", str(source.tables[0])))
        except Exception as e:  # the engine rejected the query: report it, keep going
            v.sql_problem = str(e).split("\n")[0][:200]
            continue
        file = safe_name(v.sheet)
        write_csv(folder / f"{file}.expected.csv", [f.label.strip() or "Text" for f in v.fields()], rows)
        (folder / f"{file}.dax").write_text(queries[v.sheet], encoding="utf-8")
        done[v.sheet] = len(rows)
    emit(message=f"Expected numbers saved for {len(done)} of {len(visuals)} sheets")
    return done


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
