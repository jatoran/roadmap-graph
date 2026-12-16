"""Generated views: views/INDEX.md for agents and views/roadmap.html for people."""
from __future__ import annotations

from datetime import date

from . import html_view, views
from .model import Roadmap, write_text_atomic

VIEW_FILES = ("INDEX.md", "roadmap.html")


def render_all(roadmap: Roadmap, today: date) -> dict[str, str]:
    ctx = views.Context(roadmap, today)
    return {"INDEX.md": views.index_md(ctx), "roadmap.html": html_view.render(ctx)}


def write_views(roadmap: Roadmap, today: date) -> list[str]:
    changed = []
    for name, text in render_all(roadmap, today).items():
        path = roadmap.views_path(name)
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            write_text_atomic(path, text)
            changed.append(f"views/{name}")
    return changed
