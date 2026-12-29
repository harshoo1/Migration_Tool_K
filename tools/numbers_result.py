"""Show the numbers check of the current commit. Waits for it to finish if it is still running.

    .venv/bin/python tools/numbers_result.py

The check runs on GitHub after a push (see docs/DESIGN.md). Needs no GitHub login for a public repository.
"""

from __future__ import annotations

import re
import subprocess
import sys
import time


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def main() -> int:
    sha, branch = git("rev-parse", "HEAD"), git("rev-parse", "--abbrev-ref", "HEAD")
    saved = "numbers-check-" + re.sub(r"[^A-Za-z0-9._-]+", "-", branch)
    for _ in range(30):  # read with git, because GitHub allows only 60 anonymous API requests an hour
        found = subprocess.run(["git", "fetch", "-q", "-f", "origin", f"{saved}:refs/remotes/origin/{saved}"], capture_output=True)
        run = git("show", f"origin/{saved}:RUN.txt") if found.returncode == 0 else ""
        if sha in run:
            break
        print("No result yet, it takes about 8 minutes", flush=True)
        time.sleep(60)
    else:
        print("No result after 30 minutes. Is this commit pushed, and does it change code, tests or samples? See the Actions page on GitHub.")
        return 1
    print(run)
    for f in git("ls-tree", "-r", "--name-only", f"origin/{saved}").splitlines():
        if f.endswith("NUMBERS_CHECK.md"):
            text = git("show", f"origin/{saved}:{f}")
            print(f"\n{f.split('/')[0]}: " + (re.search(r"\*\*(.+?)\*\*", text) or [None, "no result"])[1])
            print("\n".join(x for x in text.splitlines() if x.startswith("|") and "Different" in x))
    return 0 if "job success" in run else 1


if __name__ == "__main__":
    sys.exit(main())
