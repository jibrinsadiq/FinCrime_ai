"""Build the FinCrime AI status summary from CHECKLIST.md.

Usage (from the project folder):
    python tools/status.py              # print the summary
    python tools/status.py --day 2      # show Day 2 as the current day
    python tools/status.py --write      # also replace the summary block in PROGRESS.md

The current day defaults to the first day that is not 100% done.
Only standard-library Python is needed.
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECKLIST = ROOT / "CHECKLIST.md"
PROGRESS = ROOT / "PROGRESS.md"
START, END = "<!-- STATUS:START -->", "<!-- STATUS:END -->"
WIDTH = 44  # column where the counts start

DAY_RE = re.compile(r"^## (Day (\d+): (.+)|Stretch)\s*$")
GROUP_RE = re.compile(r"^### (.+?)\s*$")
NOTE_RE = re.compile(r"^> note:\s*(.+?)\s*$")
TASK_RE = re.compile(r"^- \[([ xX~])\] (\S+) (.+?)\s*$")
MAP_RE = re.compile(r"^## Where it is \(repo: (.+?)\)\s*$")
ROW_RE = re.compile(r"^\|\s*(.+?)\s*\|\s*(.+?)\s*\|\s*$")
MAX_REMAINING = 8


@dataclass
class Group:
    name: str
    note: str = ""
    tasks: list[tuple[bool, str, str]] = field(default_factory=list)  # (done, id, text)

    @property
    def done(self) -> int:
        return sum(t[0] for t in self.tasks)

    @property
    def total(self) -> int:
        return len(self.tasks)


@dataclass
class Day:
    number: int | None  # None = Stretch
    title: str
    groups: list[Group] = field(default_factory=list)

    @property
    def done(self) -> int:
        return sum(g.done for g in self.groups)

    @property
    def total(self) -> int:
        return sum(g.total for g in self.groups)


def parse(text: str) -> tuple[list[Day], str, list[tuple[str, str]]]:
    days: list[Day] = []
    repo, file_map, in_map = "", [], False
    for line in text.splitlines():
        if m := MAP_RE.match(line):
            repo, in_map = m.group(1), True
        elif in_map:
            if (m := ROW_RE.match(line)) and m.group(1) != "Path" and not set(m.group(1)) <= set("-:"):
                file_map.append((m.group(1), m.group(2)))
            elif line.startswith("## "):
                in_map = False
        elif m := DAY_RE.match(line):
            days.append(Day(int(m.group(2)), m.group(3)) if m.group(2) else Day(None, "Stretch"))
        elif (m := GROUP_RE.match(line)) and days:
            days[-1].groups.append(Group(m.group(1)))
        elif (m := NOTE_RE.match(line)) and days and days[-1].groups:
            days[-1].groups[-1].note = m.group(1)
        elif (m := TASK_RE.match(line)) and days:
            if not days[-1].groups:
                days[-1].groups.append(Group("Tasks"))
            days[-1].groups[-1].tasks.append((m.group(1).lower() == "x", m.group(2), m.group(3)))
    return days, repo, file_map


def dots(label: str) -> str:
    pad = WIDTH - len(label) - 1
    return f"{label} {'.' * max(pad, 2)}"


def pct(done: int, total: int) -> str:
    return f"{round(100 * done / total) if total else 0}%"


def status_icon(done: int, total: int, note: str = "") -> str:
    if total and done == total:
        return "  ✅"
    if done == 0:
        return f"  ⏳ {note}" if note else ""
    return f"  ⏳ {note}" if note else "  ⏳"


def build(days: list[Day], current: int | None, repo: str = "", file_map: list[tuple[str, str]] | None = None) -> str:
    core = [d for d in days if d.number is not None]
    done, total = sum(d.done for d in core), sum(d.total for d in core)
    if current is None:
        current = next((d.number for d in core if d.done < d.total), core[-1].number)
    cur = next(d for d in core if d.number == current)

    lines = [f"{dots('OVERALL PROJECT STATUS')} {done}/{total} ({pct(done, total)})", ""]
    for d in days:
        label = f"  Day {d.number}  {d.title}" if d.number is not None else f"  {d.title}"
        notes = "; ".join(g.note for g in d.groups if g.note and g.done < g.total)
        icon = ""
        if d.total and d.done == d.total:
            icon = "  ✅"
        elif d.done:
            icon = f"  ⏳ ({notes})" if notes else "  ⏳"
        lines.append(f"{dots(label)} {d.done:>2}/{d.total}{icon}")

    lines += ["", f"{dots(f'DAY {cur.number}: {cur.title.upper()}')} {cur.done}/{cur.total} ({pct(cur.done, cur.total)})"]
    for g in cur.groups:
        lines.append(f"{dots('  ' + g.name)} {g.done}/{g.total}{status_icon(g.done, g.total, g.note)}")

    remaining = [f"{tid} {text}" for g in cur.groups for ok, tid, text in g.tasks if not ok]
    lines.append("")
    if not remaining:
        lines.append(f"  Remaining: none, Day {cur.number} complete")
    elif len(remaining) == 1:
        lines.append(f"  Remaining: {remaining[0]}")
    else:
        lines.append("  Remaining:")
        lines += [f"    - {r}" for r in remaining[:MAX_REMAINING]]
        if len(remaining) > MAX_REMAINING:
            lines.append(f"    + {len(remaining) - MAX_REMAINING} more (see CHECKLIST.md)")
    lines.append(f"  Overall project: {done}/{total} ({pct(done, total)})")

    if file_map:
        lines += ["", f"  Where it is (repo: {repo}):" if repo else "  Where it is (repo):"]
        lines += [f"    {path:<32} {desc}" for path, desc in file_map]
    return "\n".join(lines)


def write_progress(summary: str) -> None:
    text = PROGRESS.read_text(encoding="utf-8")
    block = f"{START}\n_Last generated: {date.today().isoformat()} by `tools/status.py`_\n\n```\n{summary}\n```\n{END}"
    if START in text and END in text:
        before, rest = text.split(START, 1)
        after = rest.split(END, 1)[1]
        text = before + block + after
    else:
        text = text.rstrip() + "\n\n## Latest summary\n\n" + block + "\n"
    PROGRESS.write_text(text, encoding="utf-8")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # emoji on Windows consoles
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--day", type=int, help="day to show in detail (default: first unfinished day)")
    ap.add_argument("--write", action="store_true", help="update the summary block in PROGRESS.md")
    args = ap.parse_args()

    days, repo, file_map = parse(CHECKLIST.read_text(encoding="utf-8"))
    summary = build(days, args.day, repo, file_map)
    print(summary)
    if args.write:
        write_progress(summary)
        print("\nPROGRESS.md updated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
