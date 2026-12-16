"""The activity log: one JSON line per command, so any run or edit can be reconstructed afterward.

Written to `<roadmap>/.logs/roadmap.jsonl` (ignored by Git) and rolled over by size: past MAX_BYTES the file
becomes `roadmap.jsonl.1`, older generations shift up, and the oldest beyond KEEP is overwritten. Commands
are short-lived processes, often several at once from parallel sessions, so each record opens, appends and
closes the file; a rollover that Windows refuses because another process has the file open is skipped and
retried by the next command. A log that cannot be written never fails the command; it says so on stderr.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

LOG_DIR = ".logs"
LOG_FILE = "roadmap.jsonl"
MAX_BYTES = 2_000_000
KEEP = 5


def log_path(base: Path) -> Path:
    return base / LOG_DIR / LOG_FILE


def _roll(path: Path) -> None:
    try:
        if path.stat().st_size < MAX_BYTES:
            return
    except FileNotFoundError:
        return
    try:
        for n in range(KEEP - 1, 0, -1):
            older = path.with_name(f"{path.name}.{n}")
            if older.exists():
                os.replace(older, path.with_name(f"{path.name}.{n + 1}"))
        os.replace(path, path.with_name(f"{path.name}.1"))
    except PermissionError:
        pass  # another process holds a generation open; the next command rolls it over


def record(base: Path, entry: dict) -> None:
    """Append one record: UTC timestamp, severity, component, process id, then the entry's fields."""
    line = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": entry.pop("level", "info"), "component": "roadmap", "pid": os.getpid(), **entry}
    try:
        path = log_path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        _roll(path)
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(line, ensure_ascii=False, separators=(",", ":"), default=str) + "\n")
    except OSError as exc:
        print(f"roadmap: activity log not written ({exc})", file=sys.stderr)
