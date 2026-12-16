"""Needs on other roadmaps: `<name>:<id>` in a node's `needs`, resolved through the catalog.

A link is rare and deliberate: one roadmap's node truly waits on another roadmap's node. The resolver loads
the named roadmap from its registered folder and evaluates only that node and what it depends on, as of the
same date. Done or decided meets the need; dropped or not taken strands the dependent; anything else leaves it
waiting. A link that cannot be resolved (no catalog entry, a missing folder or node, a loop of needs across
roadmaps) is a `check` warning, never an error, and leaves the dependent waiting: another roadmap's problems
must never block edits here.
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from . import graph
from .catalog import Catalog
from .model import EXTERNAL_RE, VIEWS_DIR, Roadmap, is_roadmap_dir, load


class Resolver:
    """Answers `name:ID` for one date, loading each named roadmap once and sharing itself with them, so their
    own links resolve too. A need that comes back around to itself is reported as a loop."""

    def __init__(self, catalog: Catalog | None, today: date):
        self.catalog = catalog
        self.today = today
        self.loaded: dict[str, tuple[Roadmap, graph.Evaluator] | str] = {}
        self.results: dict[str, graph.External] = {}
        self.pending: set[str] = set()
        self.loops: set[str] = set()  # refs that came back around to themselves while being resolved

    def roadmap(self, name: str) -> tuple[Roadmap, graph.Evaluator] | str:
        """The named roadmap and its evaluator, or why it cannot be read."""
        if name not in self.loaded:
            self.loaded[name] = self._load(name)
        return self.loaded[name]

    def _load(self, name: str) -> tuple[Roadmap, graph.Evaluator] | str:
        if self.catalog is None:
            return "no catalog to look it up in"
        path = self.catalog.path_of(name)
        if path is None:
            return f"no roadmap named {name} in the catalog ({self.catalog.path})"
        if not is_roadmap_dir(path):
            return f"{name}'s registered folder {path.as_posix()} is not a roadmap"
        roadmap = load(path)
        roadmap.name, roadmap.resolver = name, self
        return roadmap, graph.Evaluator(roadmap, self.today)

    def __call__(self, ref: str) -> graph.External:
        if ref in self.results:
            return self.results[ref]
        match = EXTERNAL_RE.match(ref)
        if not match:
            return graph.External(ref, None, problem="a need on another roadmap is <name>:<ID>, such as home-renovation:W40")
        if ref in self.pending:
            self.loops.add(ref)
            return graph.External(ref, None, problem="a loop: it needs, through other roadmaps, the node asking for it")
        name, node_id = match.groups()
        found = self.roadmap(name)
        if isinstance(found, str):
            result = graph.External(ref, None, problem=found)
        elif node_id not in found[0].nodes:
            result = graph.External(ref, None, problem=f"{name} has no node {node_id}")
        else:
            roadmap, evaluator = found
            self.pending.add(ref)
            try:
                state = evaluator.info(node_id).state
            finally:
                self.pending.discard(ref)
            node = roadmap.nodes[node_id]
            why = graph.why_dead(roadmap.nodes, node_id, self) if state in graph.DEAD else ""
            href = (roadmap.base / VIEWS_DIR / "roadmap.html").as_posix() + f"#{node_id}"
            result = graph.External(ref, state, node.get("title", ""), why, "", href,
                                    kind=node.get("kind", ""))
        self.results[ref] = result
        return result


def attach(roadmap: Roadmap, today: date, catalog: Catalog | None) -> Roadmap:
    """Give a roadmap its catalog name and a resolver for its links; returns it."""
    roadmap.name = catalog.name_for(roadmap.base) if catalog else None
    roadmap.resolver = Resolver(catalog, today)
    return roadmap


def relative_href(target: str, views_dir: Path) -> str:
    """A link from one roadmap's views folder to a page elsewhere on disk."""
    path, _, anchor = target.partition("#")
    try:
        rel = Path(os.path.relpath(Path(path).resolve(), views_dir.resolve())).as_posix()
    except ValueError:  # another drive on Windows
        rel = Path(path).resolve().as_uri()
    return rel + (f"#{anchor}" if anchor else "")
