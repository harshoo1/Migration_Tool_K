# Working on the tool together

## Set up

Needs Python 3.11 or newer and Git. No Tableau, no Power BI and no Windows.

```bash
git clone https://github.com/harshoo1/Migration_Tool_K.git
cd Migration_Tool_K
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

On Windows, use `.venv\Scripts\python` instead of `.venv/bin/python`.

With Claude Code: open the folder and say "continue the work". It reads `CLAUDE.md` by itself, and that points to everything else.

## Take a task

1. Pick one in [docs/TASKS.md](docs/TASKS.md). Tasks list the files they touch, so choose one that does not share files with a task somebody is on.
2. Create the branch `task/<number>-<short-name>` from `main` and push it at once. The branch is how others see that the task is taken.
3. Open a pull request to `main` when it is done. It must include the tests and the updated documents.
4. Merge `main` into your branch before the pull request if others merged meanwhile. `sheets.py` changes often, so keep branches short.

To push branches you need to be a collaborator of the repository. Otherwise work in a fork.

## Checks

| Check | Where | Command |
|---|---|---|
| Tests | Your computer, and GitHub on each pull request | `.venv/bin/python -m pytest` |
| Numbers on Microsoft's engine | GitHub, after each push that changes code, tests or samples | `.venv/bin/python tools/numbers_result.py` |
| Real workbooks: what converts, what stops the rest | Your computer | `.venv/bin/python tools/try_all.py` |
| Microsoft's report validator (optional, needs Node) | Your computer, used by the two commands above when installed | `npm install -g @microsoft/powerbi-report-authoring-cli` |

Each branch has its own numbers check and its own result branch, `numbers-check-<branch>`. Nobody edits those branches.
In a fork, turn on GitHub Actions once under the Actions tab.

## Workbooks to try

Put any `.twbx` in `sample_dashboards/Tableau_samples/`. Git ignores them, except the shared Urban Audit sample. This repository is public and workbooks are usually someone else's work, so never force one in.

The public dashboards used so far are listed in [docs/STATUS.md](docs/STATUS.md). They can be downloaded from [Tableau Public](https://public.tableau.com) by name.
