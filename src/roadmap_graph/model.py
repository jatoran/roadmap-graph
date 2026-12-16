"""A roadmap's data: node schema, its registry and settings, loading, and canonical writing."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

SCHEMA = "roadmap-graph:1"

KINDS = ("work", "ask", "decision", "milestone", "recurring")
STATUSES = {
    "work": ("planned", "active", "done", "dropped"),
    "ask": ("planned", "active", "done", "dropped"),
    "decision": ("open", "decided", "dropped"),
    "milestone": ("dropped",),
    "recurring": ("dropped",),  # never done: each occurrence moves `due` on (recurrence.py)
}
# Kinds whose status may be absent: their state follows from their needs (a milestone) or their dates (recurring).
STATUSLESS = frozenset({"milestone", "recurring"})
COMMITMENTS = ("committed", "proposed", "exploratory")
# P1 first; a node without a priority is the default, P2. Ranking also inherits from what waits on a node (graph.ranking).
PRIORITIES = ("P1", "P2", "P3", "P4")
DEFAULT_PRIORITY = "P2"
# Every notes file (node, family, lane or roadmap.md) is read whole by `show`, `family` and the HTML view;
# past this many characters `check` and every edit of its node warn that it needs condensing.
NOTES_LIMIT = 8000

# Canonical key order of a node file; nested objects have their own order.
FIELD_ORDER = (
    "id", "kind", "title", "lane", "status", "commitment", "priority", "owner", "who",
    "summary", "question", "options", "recommendation", "chosen", "answer",
    "decided_on", "decided_by", "revisit", "next", "done_when", "needs", "when",
    "not_before", "due", "every", "lead", "families", "tags", "project", "refs", "sent_on", "last_done", "done",
    "dropped", "created_on", "updated_on",
)
COMMON_FIELDS = {
    "id", "kind", "title", "lane", "summary", "commitment", "priority", "owner", "next", "done_when",
    "needs", "when", "not_before", "due", "families", "tags", "project", "refs", "created_on", "updated_on",
}
KIND_FIELDS = {
    "work": COMMON_FIELDS | {"status", "done", "dropped"},
    "ask": COMMON_FIELDS | {"status", "who", "sent_on", "done", "dropped"},
    "decision": COMMON_FIELDS | {"status", "question", "options", "recommendation", "chosen",
                                 "answer", "decided_on", "decided_by", "revisit", "dropped"},
    "milestone": COMMON_FIELDS | {"status", "dropped"},
    "recurring": COMMON_FIELDS | {"status", "every", "lead", "last_done", "dropped"},
}
REQUIRED = {
    "work": ("id", "kind", "title", "lane", "summary", "status", "created_on", "updated_on"),
    "ask": ("id", "kind", "title", "lane", "summary", "status", "who", "created_on", "updated_on"),
    "decision": ("id", "kind", "title", "lane", "summary", "status", "question", "created_on", "updated_on"),
    "milestone": ("id", "kind", "title", "lane", "summary", "created_on", "updated_on"),
    "recurring": ("id", "kind", "title", "lane", "summary", "every", "due", "created_on", "updated_on"),
}
STRING_FIELDS = {
    "id", "kind", "title", "lane", "status", "commitment", "priority", "owner", "who", "summary", "question",
    "recommendation", "chosen", "answer", "decided_on", "decided_by", "revisit", "next",
    "done_when", "not_before", "due", "every", "lead", "project", "sent_on", "created_on", "updated_on",
}
LIST_FIELDS = {"needs", "families", "tags", "refs"}
SORTED_LISTS = {"needs", "families", "tags"}
DATE_FIELDS = {"decided_on", "not_before", "due", "sent_on", "created_on", "updated_on"}
SOFT_LIMITS = {"title": 90, "summary": 500, "next": 300, "done_when": 300, "question": 200}

ID_RE = re.compile(r"^([A-Z]+)(\d+)$")
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# A need on a node in another registered roadmap: <catalog name>:<id>, such as home-renovation:W40 (links.py).
EXTERNAL_RE = re.compile(r"^([a-z0-9][a-z0-9-]*):([A-Z]+\d+)$")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")

REGISTRY_FILE = "registry.json"
NODES_DIR = "nodes"
NOTES_DIR = "notes"
VIEWS_DIR = "views"
GLOBAL_NOTES = "roadmap.md"
DEFAULT_REFS_ROOT = ".."  # a roadmap usually lives in <project>/roadmap/, and its refs name project files


def natural_key(node_id: str) -> tuple:
    """OS2 sorts before OS10; ids that do not match the pattern (external needs among them) sort last by text."""
    match = ID_RE.match(node_id)
    if not match:
        return ("~", 0, node_id)
    return (match.group(1), int(match.group(2)), node_id)


def is_external(node_id: str) -> bool:
    return isinstance(node_id, str) and ":" in node_id


def valid_day(text: str) -> bool:
    if not isinstance(text, str) or not DAY_RE.match(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def valid_day_or_month(text: str) -> bool:
    if isinstance(text, str) and MONTH_RE.match(text):
        year, month = text.split("-")
        return 1 <= int(month) <= 12 and int(year) > 1900
    return valid_day(text)


def is_roadmap_dir(path: Path) -> bool:
    """A roadmap folder holds registry.json and nodes/."""
    return (path / REGISTRY_FILE).is_file() and (path / NODES_DIR).is_dir()


@dataclass
class LoadProblem:
    path: str
    message: str


@dataclass
class Roadmap:
    """The loaded roadmap. `nodes` maps id to its parsed JSON object; `raw` keeps each file's text.

    `name` is its catalog name when it is registered, and `resolver` answers needs on other roadmaps
    (links.Resolver); both are None for a roadmap read on its own."""

    base: Path
    registry: dict
    nodes: dict[str, dict] = field(default_factory=dict)
    raw: dict[str, str] = field(default_factory=dict)
    files: dict[str, Path] = field(default_factory=dict)
    problems: list[LoadProblem] = field(default_factory=list)
    name: str | None = None
    resolver: object | None = None

    # ----------------------------------------------------------------- settings
    @property
    def title(self) -> str:
        value = self.registry.get("title")
        return value if isinstance(value, str) and value else "Roadmap"

    @property
    def timezone(self) -> str | None:
        value = self.registry.get("timezone")
        return value if isinstance(value, str) and value else None

    @property
    def refs_root(self) -> Path:
        """The folder `project` and `refs` paths are relative to."""
        value = self.registry.get("refs_root")
        return (self.base / (value if isinstance(value, str) and value else DEFAULT_REFS_ROOT)).resolve()

    # ----------------------------------------------------------------- registry helpers
    @property
    def lanes(self) -> list[dict]:
        return self.registry.get("lanes", [])

    @property
    def lane_keys(self) -> list[str]:
        return [lane["key"] for lane in self.lanes if isinstance(lane, dict) and "key" in lane]

    @property
    def families(self) -> dict:
        return self.registry.get("families", {})

    @property
    def tags(self) -> dict:
        return self.registry.get("tags", {})

    @property
    def parties(self) -> dict:
        return self.registry.get("parties", {})

    @property
    def prefixes(self) -> dict:
        return self.registry.get("prefixes", {})

    def lane_title(self, key: str) -> str:
        return next((lane.get("title", key) for lane in self.lanes if lane["key"] == key), key)

    # ----------------------------------------------------------------- paths
    def node_path(self, node_id: str) -> Path:
        return self.base / NODES_DIR / f"{node_id}.json"

    def notes_path(self, node_id: str) -> Path:
        return self.base / NOTES_DIR / f"{node_id}.md"

    def family_notes_path(self, key: str) -> Path:
        return self.base / NOTES_DIR / "families" / f"{key}.md"

    def lane_notes_path(self, key: str) -> Path:
        return self.base / NOTES_DIR / "lanes" / f"{key}.md"

    def global_notes_path(self) -> Path:
        return self.base / NOTES_DIR / GLOBAL_NOTES

    def notes_rel(self, path: Path) -> str:
        """A notes file named relative to notes/, as `check` reports it."""
        return path.relative_to(self.base / NOTES_DIR).as_posix()

    def views_path(self, name: str) -> Path:
        return self.base / VIEWS_DIR / name

    def rel(self, path: Path) -> str:
        try:
            return path.relative_to(self.base).as_posix()
        except ValueError:
            return path.as_posix()

    def next_id(self, prefix: str) -> str:
        numbers = [int(m.group(2)) for i in self.nodes if (m := ID_RE.match(i)) and m.group(1) == prefix]
        width = max((len(m.group(2)) for i in self.nodes if (m := ID_RE.match(i)) and m.group(1) == prefix), default=2)
        return f"{prefix}{(max(numbers, default=0) + 1):0{width}d}"


def load(base: Path) -> Roadmap:
    base = Path(base)
    registry_path = base / REGISTRY_FILE
    problems: list[LoadProblem] = []
    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        registry = {}
        problems.append(LoadProblem(REGISTRY_FILE, "registry.json is missing"))
    except json.JSONDecodeError as exc:
        registry = {}
        problems.append(LoadProblem(REGISTRY_FILE, f"invalid JSON: {exc}"))
    if not isinstance(registry, dict):
        problems.append(LoadProblem(REGISTRY_FILE, "registry.json must hold one JSON object"))
        registry = {}
    roadmap = Roadmap(base=base, registry=registry, problems=problems)
    nodes_dir = base / NODES_DIR
    for path in sorted(nodes_dir.glob("*.json")) if nodes_dir.is_dir() else []:
        text = path.read_text(encoding="utf-8")
        rel = f"{NODES_DIR}/{path.name}"
        try:
            node = json.loads(text)
        except json.JSONDecodeError as exc:
            problems.append(LoadProblem(rel, f"invalid JSON: {exc}"))
            continue
        if not isinstance(node, dict):
            problems.append(LoadProblem(rel, "a node file must hold one JSON object"))
            continue
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id:
            problems.append(LoadProblem(rel, "missing \"id\""))
            continue
        if node_id in roadmap.nodes:
            problems.append(LoadProblem(rel, f"duplicate id {node_id} (also {roadmap.rel(roadmap.files[node_id])})"))
            continue
        roadmap.nodes[node_id] = node
        roadmap.raw[node_id] = text
        roadmap.files[node_id] = path
    return roadmap


# --------------------------------------------------------------------------- canonical form

def _ordered(obj: dict, order: tuple) -> dict:
    out = {key: obj[key] for key in order if key in obj}
    out.update({key: obj[key] for key in sorted(obj) if key not in out})
    return out


def canonical(node: dict) -> dict:
    out = _ordered(node, FIELD_ORDER)
    for key in SORTED_LISTS:
        if isinstance(out.get(key), list) and all(isinstance(v, str) for v in out[key]):
            out[key] = sorted(dict.fromkeys(out[key]), key=natural_key)
    if isinstance(out.get("options"), list):
        out["options"] = [_ordered(o, ("key", "label", "note")) if isinstance(o, dict) else o for o in out["options"]]
    if isinstance(out.get("when"), list):
        out["when"] = [_ordered(w, ("decision", "is")) if isinstance(w, dict) else w for w in out["when"]]
    for key in ("done", "dropped", "last_done"):
        if isinstance(out.get(key), dict):
            out[key] = _ordered(out[key], ("on", "due", "evidence", "reason", "replaced_by"))
    return out


def dump(node: dict) -> str:
    return json.dumps(canonical(node), indent=2, ensure_ascii=False) + "\n"


def write_text_atomic(path: Path, text: str) -> None:
    """Write through a temporary sibling and rename over the target.

    Retries the rename briefly, because Windows refuses it while an indexer holds the file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    for attempt in range(8):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.15 * (attempt + 1))


def save_node(roadmap: Roadmap, node: dict) -> None:
    path = roadmap.node_path(node["id"])
    text = dump(node)
    write_text_atomic(path, text)
    roadmap.nodes[node["id"]] = canonical(node)
    roadmap.raw[node["id"]] = text
    roadmap.files[node["id"]] = path


def registry_text(registry: dict) -> str:
    return json.dumps(registry, indent=2, ensure_ascii=False) + "\n"


def save_registry(roadmap: Roadmap) -> None:
    write_text_atomic(roadmap.base / REGISTRY_FILE, registry_text(roadmap.registry))
