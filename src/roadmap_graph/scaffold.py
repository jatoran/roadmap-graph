"""`roadmap init`: a new roadmap folder that checks clean, ready for its first nodes."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from . import check as checker
from . import render
from .model import NODES_DIR, REGISTRY_FILE, SCHEMA, KEY_RE, is_roadmap_dir, load, registry_text, write_text_atomic

DEFAULT_PREFIXES = {
    "W": {"title": "work", "kinds": ["work"]},
    "A": {"title": "asks: someone else must act", "kinds": ["ask"]},
    "Q": {"title": "decisions", "kinds": ["decision"]},
    "M": {"title": "milestones", "kinds": ["milestone"]},
    "R": {"title": "recurring items", "kinds": ["recurring"]},
}
DEFAULT_LANE = {"key": "main", "title": "Main",
                "summary": "All work, until it splits into parallel lanes (`roadmap define lane`)."}
GITIGNORE = "# The roadmap command's activity log: local, rolled over by size\n.logs/\n"


class ScaffoldError(Exception):
    """A folder that cannot become a new roadmap."""


def registry_for(title: str, timezone: str | None = None, refs_root: str | None = None, owner: str | None = None,
                 lanes: list[tuple[str, str, str]] | None = None) -> dict:
    lane_list = [{"key": k, "title": t, "summary": s} for k, t, s in lanes] if lanes else [dict(DEFAULT_LANE)]
    for lane in lane_list:
        if not KEY_RE.match(lane["key"]):
            raise ScaffoldError(f"lane key {lane['key']!r} must be kebab-case")
    registry = {"schema": SCHEMA, "title": title}
    if timezone:
        registry["timezone"] = timezone
    registry["refs_root"] = refs_root or ".."
    registry.update({
        "prefixes": DEFAULT_PREFIXES,
        "lanes": lane_list,
        "families": {},
        "tags": {},
        "parties": {"owner": owner or "the roadmap's owner"},
    })
    return registry


def init(path: Path, title: str, today: date, timezone: str | None = None, refs_root: str | None = None,
         owner: str | None = None, lanes: list[tuple[str, str, str]] | None = None) -> list[str]:
    """Create the roadmap folder; returns the files written. Refuses a folder that is not new or empty."""
    path = Path(path).resolve()
    if is_roadmap_dir(path):
        raise ScaffoldError(f"{path.as_posix()} is already a roadmap; `roadmap register {path.as_posix()} --name <name>` "
                            f"adds it to the catalog")
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise ScaffoldError(f"{path.as_posix()} exists and is not an empty folder; give a new one, such as <project>/roadmap")
    registry = registry_for(title, timezone, refs_root, owner, lanes)
    (path / NODES_DIR).mkdir(parents=True, exist_ok=True)
    write_text_atomic(path / NODES_DIR / ".gitkeep", "")
    write_text_atomic(path / REGISTRY_FILE, registry_text(registry))
    write_text_atomic(path / ".gitignore", GITIGNORE)
    roadmap = load(path)
    errors = [i for i in checker.check(roadmap, today, views=False) if i.level == "error"]
    if errors:
        raise ScaffoldError("the new roadmap does not check clean:\n" + "\n".join(i.line() for i in errors))
    return [REGISTRY_FILE, f"{NODES_DIR}/", ".gitignore"] + render.write_views(roadmap, today)
