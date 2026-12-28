"""Write the migration report the person reads, plus the same facts as JSON."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

WORDS = {"rule": "Converted", "check": "Converted, check", "inline": "Converted in place",
         "claude": "Written by Claude, review", "manual": "Not converted", "converted": "Converted"}


def cell(s: str) -> str:
    return " ".join(str(s).split()).replace("|", "\\|")


def write_summary(target: Path, wb, model, visuals, expected, problems, files: int, data_lines: list[dict]) -> dict:
    vs = list(visuals.values())
    fs = model.formulas

    def count(items, *states):
        return sum(i.status in states for i in items)
    result = {
        "name": wb.name, "folder": str(target), "files": files,
        "formulas": len(fs), "formulas_rule": count(fs, "rule", "inline"), "formulas_check": count(fs, "check"),
        "formulas_claude": count(fs, "claude"), "formulas_manual": count(fs, "manual"),
        "sheets": len(vs), "sheets_converted": count(vs, "converted"), "sheets_check": count(vs, "check"),
        "sheets_manual": count(vs, "manual"), "expected": len(expected),
        "file_problems": len(problems),
        "tables": len(data_lines), "tables_match": sum(x["matches"] for x in data_lines), "numbers_verified": False,
    }
    out = [f"# Migration report: {wb.name}", "",
           "**The numbers have not been compared with Power BI yet.** The files are checked for form, "
           "and the numbers to compare against are in the `checks` folder.", "",
           "| | Total | Converted | Converted, check | Written by Claude | Not converted |", "|---|---|---|---|---|---|",
           f"| Sheets | {len(vs)} | {result['sheets_converted']} | {result['sheets_check']} | 0 | {result['sheets_manual']} |",
           f"| Formulas | {len(fs)} | {result['formulas_rule']} | {result['formulas_check']} | {result['formulas_claude']} | {result['formulas_manual']} |",
           "", f"Expected numbers were worked out for {len(expected)} of {len(vs)} sheets. File and formula checks found {len(problems)} problems.", "",
           f"Data: rows and totals written for Power BI match Tableau's data in {result['tables_match']} of {len(data_lines)} tables.", ""]
    if problems:
        out += ["## Problems in the files", ""] + [f"- {p}" for p in problems] + [""]
    todo = [i for i in wb.issues if i.level != "info"]
    if todo:
        out += ["## Needs attention", "", "| Where | What | Kind |", "|---|---|---|"]
        out += [f"| {cell(i.where)} | {cell(i.message)} | {'By hand' if i.level == 'manual' else 'Check'} |" for i in todo] + [""]
    out += ["## Sheets", "", "| Sheet | Power BI visual | Status | Notes |", "|---|---|---|---|"]
    for v in vs:
        notes = list(dict.fromkeys(v.notes)) + [f"Looks: {x}" for x in dict.fromkeys(v.looks)]
        if v.sheet not in expected:
            notes.append(f"No expected numbers: {v.sql_problem}.")
        out.append(f"| {cell(v.sheet)} | {v.type} | {WORDS[v.status]} | {cell(' '.join(notes))} |")
    out += ["", "## Formulas", ""]
    for f in fs:
        out += [f"### {f.source}: {f.name}", "", f"Status: {WORDS[f.status]}. {' '.join(f.notes)}".rstrip(), "",
                "```text", f.tableau.replace("\r\n", "\n").strip(), "```", ""]
        if f.dax:
            out += ["```dax", f.dax, "```", ""]
    info = [i for i in wb.issues if i.level == "info"]
    if info:
        out += ["## Also done", ""] + [f"- {i.where}: {i.message}" for i in info] + [""]
    (target / "MIGRATION_REPORT.md").write_text("\n".join(out), encoding="utf-8")
    (target / "migration_report.json").write_text(json.dumps(
        {**result, "issues": [asdict(i) for i in wb.issues], "problems": problems,
         "formula_details": [asdict(f) for f in fs],
         "sheet_details": [{"sheet": v.sheet, "type": v.type, "status": v.status, "notes": v.notes, "looks": v.looks} for v in vs]},
        indent=2, ensure_ascii=False), encoding="utf-8")
    return result
