"""Command line: `python -m migrator` opens the window, `run` works without it."""

from __future__ import annotations

import argparse
import sys

from .package import InputProblem
from .pipeline import run


def main() -> int:
    p = argparse.ArgumentParser(prog="migrator", description="Migrate Tableau workbooks to Power BI.")
    sub = p.add_subparsers(dest="command")
    r = sub.add_parser("run", help="migrate without opening the window")
    r.add_argument("source", help="a .twb/.twbx file, a folder, or a link")
    r.add_argument("--out", required=True, help="folder for the results")
    r.add_argument("--no-claude", action="store_true", help="use rules only")
    w = sub.add_parser("window", help="open the window (default)")
    w.add_argument("--no-browser", action="store_true", help="print the address instead of opening it")
    args = p.parse_args()
    if args.command != "run":
        from .window.server import serve
        serve(open_window=not getattr(args, "no_browser", False))
        return 0

    def emit(message=None, level="info", **_):
        if message:
            print(message if level in ("info", "done") else f"[{level}] {message}", flush=True)
    try:
        results = run(args.source, args.out, emit, not args.no_claude)
    except InputProblem as e:
        print(e, file=sys.stderr)
        return 1
    for x in results:
        if "error" not in x:
            print(f"\n{x['name']}: {x['sheets_converted']} of {x['sheets']} sheets converted, "
                  f"{x['sheets_check']} to check, {x['sheets_manual']} not converted. "
                  f"File problems: {x['file_problems']}.\nReport: {x['folder']}/MIGRATION_REPORT.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
