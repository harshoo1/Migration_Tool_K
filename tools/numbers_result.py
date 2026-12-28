"""Show the numbers check of the current commit. Waits for it to finish if it is still running.

    .venv/bin/python tools/numbers_result.py

The check runs on GitHub after a push (see docs/DESIGN.md). Needs no GitHub login for a public repository.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import urllib.request


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def main() -> int:
    repo = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?$", git("remote", "get-url", "origin")).group(1)
    sha, branch = git("rev-parse", "HEAD"), git("rev-parse", "--abbrev-ref", "HEAD")
    url = f"https://api.github.com/repos/{repo}/actions/workflows/check-numbers.yml/runs?head_sha={sha}&branch={branch}"
    for _ in range(40):
        runs = json.load(urllib.request.urlopen(url, timeout=30))["workflow_runs"]
        if not runs:
            print("No numbers check for this commit. Is it pushed, and does it change code, tests or samples?")
            return 1
        if runs[0]["status"] == "completed":
            break
        print(f"{runs[0]['status']}, it takes about 5 minutes", flush=True)
        time.sleep(75)
    else:
        print("Still running after 50 minutes: " + runs[0]["html_url"])
        return 1
    print(f"{runs[0]['conclusion']}: {runs[0]['html_url']}")
    saved = "numbers-check-" + re.sub(r"[^A-Za-z0-9._-]+", "-", branch)
    git("fetch", "-q", "-f", "origin", f"{saved}:refs/remotes/origin/{saved}")
    print(git("show", f"origin/{saved}:RUN.txt"))
    for f in git("ls-tree", "-r", "--name-only", f"origin/{saved}").splitlines():
        if f.endswith("NUMBERS_CHECK.md"):
            text = git("show", f"origin/{saved}:{f}")
            print(f"\n{f.split('/')[0]}: " + (re.search(r"\*\*(.+?)\*\*", text) or [None, "no result"])[1])
            print("\n".join(x for x in text.splitlines() if x.startswith("|") and "Different" in x))
    return 0 if runs[0]["conclusion"] == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
