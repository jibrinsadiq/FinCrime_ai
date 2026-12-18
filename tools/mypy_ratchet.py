"""Type-check ratchet for CI (Day 8, D23).

The code base was written without mypy, so it starts with a baseline of known errors. CI fails if a
change adds errors; when you fix some, lower the baseline in tools/mypy_baseline.txt (the script
prints the new number). Run: uv run python tools/mypy_ratchet.py
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

BASELINE = Path(__file__).with_name("mypy_baseline.txt")


def main() -> int:
    out = subprocess.run(["mypy"], capture_output=True, text=True)
    text = out.stdout + out.stderr
    errors = [line for line in text.splitlines() if ": error:" in line]
    if out.returncode not in (0, 1) or (out.returncode == 1 and not errors):
        print(text)
        print("mypy did not run cleanly")
        return 2
    baseline = int(BASELINE.read_text().strip())
    n = len(errors)
    m = re.search(r"Found \d+ errors? in \d+ files?.*", text)
    print(m.group(0) if m else "Success: no issues found")
    if n > baseline:
        print("\n".join(errors))
        print(f"\nmypy: {n} errors, baseline {baseline}. Fix the new errors above (or type the new code).")
        return 1
    if n < baseline:
        print(f"mypy: {n} errors, below the baseline of {baseline}. Lower tools/mypy_baseline.txt to {n}.")
    else:
        print(f"mypy: {n} errors = baseline {baseline}. OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
