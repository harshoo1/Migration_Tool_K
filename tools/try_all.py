"""Convert every workbook in a folder with rules only, and rank what stops their sheets.

    .venv/bin/python tools/try_all.py [folder] [--out results]

The folder is sample_dashboards by default. Use the ranking to choose the next rule:
"alone" counts the sheets that would convert if only that one thing were solved.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HARMLESS = re.compile(r"separate axes|mixes chart types|action filters|of the title|title could not|totals are the same|"
                      r"Small multiples|Distinct counts|Reference lines|Azure Maps|level of detail: check|STR of a")


def convert(book: Path, out: Path) -> dict:
    folder = out / re.sub(r"\W+", "_", book.stem)[:60]
    shutil.rmtree(folder, ignore_errors=True)
    r = subprocess.run([sys.executable, "-m", "migrator", "run", str(book), "--out", str(folder), "--no-claude"],
                       cwd=ROOT, capture_output=True, text=True)
    report = next(folder.glob("*/migration_report.json"), None)
    if r.returncode or report is None:
        return {"name": book.stem, "crash": (r.stderr.strip() or r.stdout.strip() or "no output").splitlines()[-1]}
    found = json.loads(report.read_text(encoding="utf-8"))
    exe = shutil.which("powerbi-report-author")  # Microsoft's validator, optional
    if exe:
        v = subprocess.run([exe, "validate", str(next(report.parent.glob("*.Report")))], capture_output=True, text=True)
        try:
            found["validator"] = json.loads(v.stdout)["data"]["errorCount"]
        except (ValueError, KeyError):
            found["validator"] = "did not run"
    return found


def reasons(report: dict) -> list[set[str]]:
    """For every sheet that is not converted, what stops it. Follows formulas to the first one without a rule."""
    failed = {x["name"]: x for x in report["formula_details"] if x["status"] == "manual"}

    def root(name: str, depth: int = 0) -> str | None:
        if name not in failed or depth > 20:
            return None
        why = next((n for n in failed[name]["notes"] if n.startswith("No rule")), None)
        inner = re.match(r"No rule: it uses \[(.*)\], which", why or "")
        return (root(inner.group(1), depth + 1) or why) if inner else why
    out = []
    for s in report["sheet_details"]:
        if s["status"] != "manual":
            continue
        why = set()
        for note in s["notes"]:
            if HARMLESS.search(note):
                continue
            m = re.match(r"Not converted: \[(.*)\] could not be", note)
            why.add(re.sub(r"\[.*?\]", "[x]", (m and root(m.group(1))) or note)[:150])
        out.append(why)
    return out


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("folder", nargs="?", default=ROOT / "sample_dashboards", type=Path)
    p.add_argument("--out", default=ROOT / "output" / "try_all", type=Path)
    a = p.parse_args()
    books = sorted(a.folder.rglob("*.twbx")) + sorted(b for b in a.folder.rglob("*.twb") if not b.is_dir())
    if not books:
        print(f"No .twb or .twbx in {a.folder}")
        return 1
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda b: convert(b, a.out.resolve()), books))
    every, alone, where = Counter(), Counter(), defaultdict(set)
    bad = done = total = 0
    for r in results:
        if "crash" in r:
            bad += 1
            print(f"CRASH      {r['name'][:60]}: {r['crash'][:200]}")
            continue
        ok = r["sheets"] - r["sheets_manual"]
        done, total = done + ok, total + r["sheets"]
        wrong = r["file_problems"] or r.get("validator", 0) not in (0, "did not run")
        bad += bool(wrong)
        print(f"{ok:3} of {r['sheets']:3} {r['name'][:60]}" + (f"  FILE PROBLEMS {r['file_problems']}, validator errors {r.get('validator')}" if wrong else ""))
        for why in reasons(r):
            for w in why:
                every[w] += 1
                where[w].add(r["name"])
            if len(why) == 1:
                alone[next(iter(why))] += 1
    print(f"\n{done} of {total} sheets convert. That is not accuracy: numbers are compared by the numbers check.\n")
    print("sheets  alone  workbooks  what stops them")
    for w, n in every.most_common(30):
        print(f"{n:6} {alone[w]:6} {len(where[w]):10}  {w}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
