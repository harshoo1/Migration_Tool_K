# Tableau to Power BI migration tool

Converts a Tableau workbook into a Power BI project, with a report on what was converted.

## Start

- Linux or macOS: `./start.sh`
- Windows: double-click `start.bat`

The first start installs what it needs and takes about a minute. Python 3.11 or newer is required. Claude Code is optional.

Without the window:

```bash
.venv/bin/python -m migrator run "<file, folder or link>" --out "<results folder>"
```

## Read more

- [System design](docs/DESIGN.md): how it works, what is not converted yet, phases
- `.claude/skills/`: conversion guidance used by the tool and by Claude Code

## Test

```bash
.venv/bin/python -m pip install pytest && .venv/bin/python -m pytest
```

Tests that need a workbook use the first `.twbx` in `sample_dashboards/` and are skipped if there is none.

`migrator/schemas` holds Microsoft's published Power BI file schemas (MIT licence).
