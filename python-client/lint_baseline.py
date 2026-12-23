"""Fail if flake8 or mypy report more violations than recorded in lint-baseline.json.

Usage (from python-client/):
    python lint_baseline.py flake8|mypy          # check, fail on new violations
    python lint_baseline.py flake8|mypy --update # rewrite the baseline (e.g., after fixing violations)

Violations are counted per (file, code), so unrelated edits that only shift line numbers do not cause failures.
"""

import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

BASELINE = Path(__file__).parent / "lint-baseline.json"

COMMANDS = {
    "flake8": (["flake8", ".", "--exclude", "build,dist,tmp,.git,*.egg-info"], re.compile(r"^(.+?):\d+:\d+: (\w+) ")),
    "mypy": (
        ["mypy", ".", "--non-interactive", "--exclude", "build|dist|tmp", "--cache-dir", ".mypy_cache"],
        re.compile(r"^(.+?):\d+: error: .*\[([\w-]+)\]$"),
    ),
}


def collect(tool: str) -> "Counter[str]":
    command, pattern = COMMANDS[tool]
    output = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout
    counts: "Counter[str]" = Counter()
    for line in output.splitlines():
        match = pattern.match(line)
        if match:
            counts[f"{Path(match.group(1)).as_posix()}::{match.group(2)}"] += 1
    return counts


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        return 2

    tool = sys.argv[1]
    current = collect(tool)
    baseline = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}

    if "--update" in sys.argv:
        baseline[tool] = dict(sorted(current.items()))
        BASELINE.write_text(json.dumps(baseline, indent=1, sort_keys=True) + "\n")
        print(f"Updated {BASELINE.name} for {tool}: {sum(current.values())} known violations.")
        return 0

    allowed = baseline.get(tool, {})
    new = {key: count - allowed.get(key, 0) for key, count in current.items() if count > allowed.get(key, 0)}
    fixed = sum(max(0, count - current.get(key, 0)) for key, count in allowed.items())

    if new:
        print(f"{tool}: found {sum(new.values())} new violation(s) compared to lint-baseline.json:")
        for key, count in sorted(new.items()):
            print(f"  {key}: +{count}")
        print(f"Run '{tool}' locally to see them. Fix them rather than updating the baseline.")
        return 1

    print(f"{tool}: no new violations ({sum(current.values())} known).")
    if fixed:
        print(
            f"{fixed} baseline violation(s) were fixed; run 'python lint_baseline.py {tool} --update' to lock that in."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
