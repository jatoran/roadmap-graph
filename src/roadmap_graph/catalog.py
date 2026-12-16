"""The catalog: the central registry of the roadmaps on this machine.

One JSON file, `~/.agent-shared/roadmaps/catalog.json` unless `ROADMAP_CATALOG` names another, maps each
registered roadmap's name to its folder and a few descriptive fields. It stores nothing about a roadmap's
contents: counts, states and what is next are always read live from the roadmap itself, so the catalog can
never go stale. Each project keeps owning and hosting its roadmap; registering only makes it findable by name
(`roadmap --at <name>`), reachable from other roadmaps' needs (`<name>:<id>`), and part of `portfolio` and
`check --all`.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .model import KEY_RE, is_roadmap_dir, write_text_atomic

CATALOG_ENV = "ROADMAP_CATALOG"
SCHEMA = "roadmap-graph-catalog:1"
STATUSES = ("active", "archived")
FIELDS = ("path", "title", "owner", "purpose", "status", "registered_on")
README = """# Roadmap catalog

`catalog.json` lists every roadmap registered on this machine: its name, folder, owner and purpose.
It is maintained by the `roadmap` command from the roadmap-graph package (`roadmap catalog`, `register`, `unregister`); edit it only through those commands.
It holds no roadmap content: each roadmap lives in, and is owned by, its own project.
`roadmap guide` explains the whole framework; `.logs/` holds the activity log of catalog commands.
"""


class CatalogError(Exception):
    """A catalog that cannot be read, or a registration that would make it inconsistent."""


def default_path() -> Path:
    env = os.environ.get(CATALOG_ENV)
    return Path(env) if env else Path.home() / ".agent-shared" / "roadmaps" / "catalog.json"


def same_folder(a: Path, b: Path) -> bool:
    return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))


@dataclass
class Catalog:
    path: Path
    entries: dict[str, dict]

    @classmethod
    def load(cls, path: Path | None = None) -> "Catalog":
        path = Path(path) if path else default_path()
        if not path.exists():
            return cls(path, {})
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise CatalogError(f"{path} is not valid JSON: {exc}") from exc
        if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("roadmaps"), dict):
            raise CatalogError(f'{path} must be {{"schema": "{SCHEMA}", "roadmaps": {{name: entry}}}}')
        return cls(path, data["roadmaps"])

    @property
    def log_base(self) -> Path:
        """Where catalog commands keep their activity log (`.logs/` beside catalog.json)."""
        return self.path.parent

    def save(self) -> None:
        data = {"schema": SCHEMA, "roadmaps": {k: self.entries[k] for k in sorted(self.entries)}}
        write_text_atomic(self.path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        readme = self.path.parent / "README.md"
        if not readme.exists():
            write_text_atomic(readme, README)

    def get(self, name: str) -> dict | None:
        return self.entries.get(name)

    def path_of(self, name: str) -> Path | None:
        entry = self.entries.get(name)
        return Path(entry["path"]) if entry and entry.get("path") else None

    def name_for(self, base: Path) -> str | None:
        """The name a roadmap folder is registered under, if any."""
        for name, entry in self.entries.items():
            if entry.get("path") and same_folder(Path(entry["path"]), base):
                return name
        return None

    def active(self) -> list[str]:
        return sorted(n for n, e in self.entries.items() if e.get("status", "active") == "active")

    def register(self, name: str, path: Path, today: date, title: str | None = None, owner: str | None = None,
                 purpose: str | None = None, update: bool = False) -> dict:
        """Add a roadmap, or with `update` change a registered one; returns its entry."""
        if not KEY_RE.match(name):
            raise CatalogError(f"name {name!r} must be kebab-case, such as my-app or home-renovation")
        path = Path(path).resolve()
        if not is_roadmap_dir(path):
            raise CatalogError(f"{path} is not a roadmap folder (registry.json and nodes/); `roadmap init` creates one")
        other = self.name_for(path)
        if other and other != name:
            raise CatalogError(f"{path} is already registered as {other}")
        if name in self.entries and not update:
            raise CatalogError(f"{name} is already registered ({self.entries[name].get('path')}); "
                               f"pass --update to change it")
        if update and name not in self.entries:
            raise CatalogError(f"no roadmap named {name} to update")
        entry = dict(self.entries.get(name) or {})
        entry["path"] = path.as_posix()
        for key, value in (("title", title), ("owner", owner), ("purpose", purpose)):
            if value is not None:
                entry[key] = value
        entry.setdefault("status", "active")
        entry.setdefault("registered_on", today.isoformat())
        self.entries[name] = {k: entry[k] for k in FIELDS if k in entry}
        return self.entries[name]

    def set_status(self, name: str, status: str) -> None:
        if name not in self.entries:
            raise CatalogError(f"no roadmap named {name}")
        if status not in STATUSES:
            raise CatalogError(f"status must be one of {', '.join(STATUSES)}")
        self.entries[name]["status"] = status

    def unregister(self, name: str) -> dict:
        if name not in self.entries:
            raise CatalogError(f"no roadmap named {name}")
        return self.entries.pop(name)
