"""Test fixtures: temporary roadmaps and a temporary catalog, so no test touches a real one."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from roadmap_graph import check as checker  # noqa: E402
from roadmap_graph import links, render, views  # noqa: E402
from roadmap_graph.catalog import Catalog  # noqa: E402
from roadmap_graph.cli import main  # noqa: E402
from roadmap_graph.model import dump, load  # noqa: E402

TODAY = date(2026, 10, 24)
MADE = "2026-10-01"  # created_on and updated_on of every fixture node

REGISTRY = {
    "schema": "roadmap-graph:1",
    "title": "Test roadmap",
    "timezone": "America/New_York",
    "refs_root": "..",
    "prefixes": {"OS": {"title": "work", "kinds": ["work"]}, "S": {"title": "asks", "kinds": ["ask"]},
                 "Q": {"title": "decisions", "kinds": ["decision"]}, "M": {"title": "milestones", "kinds": ["milestone"]},
                 "RC": {"title": "recurring", "kinds": ["recurring"]}},
    "lanes": [{"key": "core", "title": "Core", "summary": "The core lane."},
              {"key": "side", "title": "Side", "summary": "A parallel lane."}],
    "families": {"fam": {"title": "Family", "summary": "A family."}},
    "tags": {"security": "security work"},
    "parties": {"alex": "Alex", "sam": "Sam"},
}


def node(id, kind="work", lane="core", **kw):
    out = {"id": id, "kind": kind, "lane": lane, "title": f"Title {id}", "summary": f"Summary of {id}."}
    if kind == "work":
        out["status"] = "planned"
    elif kind == "ask":
        out.update(status="planned", who="sam")
    elif kind == "decision":
        out.update(status="open", question=f"Question {id}?", options=[{"key": "yes", "label": "Yes"}, {"key": "no", "label": "No"}])
    out.update(created_on=MADE, updated_on=MADE)
    out.update(kw)
    return out


def recurring(id="RC1", **kw):
    """A weekly recurring item; TODAY (Saturday 2026-10-24) is inside the window of one due 2026-10-26."""
    fields = {"every": "1w", "due": "2026-10-26", "done_when": "The week's check is logged."}
    fields.update(kw)
    return node(id, kind="recurring", **fields)


class Workspace:
    """A temporary folder holding a catalog and any number of roadmaps, each at <root>/<name>/roadmap."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.catalog_path = self.root / "agent-shared" / "roadmaps" / "catalog.json"

    def roadmap(self, name: str, nodes: list[dict], registry: dict | None = None) -> "Fixture":
        return Fixture(self, name, nodes, registry)

    def catalog(self) -> Catalog:
        return Catalog.load(self.catalog_path)

    def cli(self, *argv, cwd: Path | None = None, env: dict | None = None) -> tuple[int, str, str]:
        values = {"ROADMAP_TODAY": TODAY.isoformat(), "ROADMAP_CATALOG": str(self.catalog_path), "ROADMAP_DIR": None}
        values.update(env or {})
        old = {k: os.environ.get(k) for k in values}
        old_cwd = Path.cwd()
        for k, v in values.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        out, err = io.StringIO(), io.StringIO()
        try:
            if cwd is not None:
                os.chdir(cwd)
            with redirect_stdout(out), redirect_stderr(err):
                code = main(list(argv))
        finally:
            os.chdir(old_cwd)
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        return code, out.getvalue(), err.getvalue()

    def close(self):
        self.tmp.cleanup()


class Fixture:
    """One temporary roadmap at <workspace>/<name>/roadmap, with a docs/ folder beside it for refs."""

    def __init__(self, workspace: Workspace, name: str, nodes: list[dict], registry: dict | None = None):
        self.ws = workspace
        self.name = name
        self.project = workspace.root / name
        self.base = self.project / "roadmap"
        (self.base / "nodes").mkdir(parents=True)
        (self.base / "registry.json").write_text(json.dumps(registry or REGISTRY, indent=2), encoding="utf-8")
        (self.project / "docs").mkdir()
        (self.project / "docs" / "guide.md").write_text("# Guide\n\n## Real heading (2026)\n", encoding="utf-8")
        for n in nodes:
            self.write(n)

    def write(self, n: dict, text: str | None = None) -> None:
        (self.base / "nodes" / f"{n['id']}.json").write_text(text if text is not None else dump(n), encoding="utf-8", newline="\n")

    def load(self, resolve: bool = False):
        roadmap = load(self.base)
        if resolve:
            links.attach(roadmap, TODAY, self.ws.catalog())
        return roadmap

    def nodes(self) -> dict:
        return self.load().nodes

    def notes(self, name: str, text: str) -> None:
        path = self.base / "notes" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def context(self, resolve: bool = True) -> views.Context:
        return views.Context(self.load(resolve), TODAY)

    def issues(self, views=False, resolve: bool = True):
        return checker.check(self.load(resolve), TODAY, views=views)

    def errors(self, views=False, resolve: bool = True):
        return [i for i in self.issues(views, resolve) if i.level == "error"]

    def render(self):
        render.write_views(self.load(resolve=True), TODAY)

    def cli(self, *argv) -> tuple[int, str, str]:
        return self.ws.cli(*argv, env={"ROADMAP_DIR": str(self.base)})
