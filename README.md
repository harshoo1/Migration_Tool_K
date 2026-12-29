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

- [User guide](docs/USER_GUIDE.md): convert a dashboard, read the report, open it in Power BI
- [Status](docs/STATUS.md): what works, what is proven, what is not
- [Tasks](docs/TASKS.md): what to do next
- [Contributing](CONTRIBUTING.md): set up, take a task, checks
- [System design](docs/DESIGN.md): how it works and what is not converted yet
- [Plan](docs/PLAN.md) and [decisions](docs/DECISIONS.md)
- `.claude/skills/`: conversion guidance used by the tool and by Claude Code

## Test

```bash
.venv/bin/python -m pip install -r requirements-dev.txt && .venv/bin/python -m pytest
```

Tests that need a real workbook use the Urban Audit sample in `sample_dashboards/`.

`migrator/schemas` holds Microsoft's published Power BI file schemas (MIT licence).
