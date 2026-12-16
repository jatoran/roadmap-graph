"""Views across every registered roadmap: the catalog with live counts, the portfolio, and `check --all`.

Everything here is read live from each roadmap's own folder, as of each roadmap's own date (its time zone),
unless `--today` fixes one date for all.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date

from . import check as checker
from . import clock, graph, links, views
from .catalog import Catalog
from .model import is_roadmap_dir, load

PORTFOLIO_NEXT = 5  # ranked startable nodes per roadmap


@dataclass
class Opened:
    name: str
    entry: dict
    ctx: views.Context | None = None
    problem: str = ""


def open_one(catalog: Catalog, name: str, today: date | None) -> Opened:
    entry = catalog.get(name) or {}
    path = catalog.path_of(name)
    if path is None or not is_roadmap_dir(path):
        return Opened(name, entry, problem=f"folder missing or not a roadmap: {entry.get('path')}")
    roadmap = load(path)
    try:
        day = today or clock.today(roadmap.timezone)
    except clock.UnknownZone as exc:
        return Opened(name, entry, problem=str(exc))
    links.attach(roadmap, day, catalog)
    return Opened(name, entry, views.Context(roadmap, day))


def counts(ctx: views.Context) -> dict:
    states = Counter(ctx.state(i) for i in ctx.roadmap.nodes)
    asks = Counter(ctx.node(i).get("who", "?") for i in ctx.roadmap.nodes
                   if ctx.node(i).get("kind") == "ask" and ctx.state(i) in graph.LIVE)
    return {
        "nodes": len(ctx.roadmap.nodes),
        "open": sum(states[s] for s in graph.LIVE),
        "active": states["active"],
        "startable": states["ready"] + states["open"],
        "decisions_open": states["open"],
        "recurring_due": states["due"],
        "stranded": states["stranded"],
        "asks_by_who": dict(sorted(asks.items())),
    }


def catalog_data(catalog: Catalog, today: date | None) -> list[dict]:
    out = []
    for name in sorted(catalog.entries):
        entry = catalog.entries[name]
        row = {"name": name, **entry}
        if entry.get("status", "active") == "active":
            opened = open_one(catalog, name, today)
            row.update({"problem": opened.problem} if opened.problem else {"today": opened.ctx.today.isoformat(),
                                                                          **counts(opened.ctx)})
        out.append(row)
    return out


def catalog_text(catalog: Catalog, rows: list[dict]) -> str:
    if not rows:
        return (f"The catalog ({catalog.path.as_posix()}) has no roadmaps yet.\n"
                f"`roadmap init <folder> --name <name> --title \"...\"` starts one; `roadmap register <folder> --name <name>` adds an existing one.")
    out = [f"Roadmap catalog: {catalog.path.as_posix()} ({len(rows)} registered)", ""]
    for row in rows:
        out.append(f"{row['name']}: {row.get('title', '')} [{row.get('status', 'active')}]")
        out.append(f"  {row.get('path')}")
        if row.get("owner") or row.get("purpose"):
            out.append("  " + " | ".join(x for x in (row.get("owner"), row.get("purpose")) if x))
        if row.get("problem"):
            out.append(f"  PROBLEM {row['problem']}")
        elif "nodes" in row:
            out.append(f"  {row['nodes']} nodes, {row['open']} open: {row['active']} active, {row['startable']} can start, "
                       f"{row['recurring_due']} recurring due, {row['stranded']} stranded")
    out += ["", "`roadmap --at <name> overview` reads one; `roadmap portfolio` shows what is next in each."]
    return "\n".join(out)


def portfolio_data(catalog: Catalog, today: date | None) -> list[dict]:
    out = []
    for name in catalog.active():
        opened = open_one(catalog, name, today)
        row = {"name": name, "title": opened.entry.get("title"), "path": opened.entry.get("path")}
        if opened.problem:
            row["problem"] = opened.problem
            out.append(row)
            continue
        ctx = opened.ctx
        startable = ctx.ranked(i for i in ctx.roadmap.nodes if ctx.state(i) in views.STARTABLE)
        active = ctx.ranked(i for i in ctx.roadmap.nodes if ctx.state(i) == "active")
        row.update({
            "today": ctx.today.isoformat(), **counts(ctx),
            "in_progress": [_brief(ctx, i) for i in active],
            "recurring_due": [_brief(ctx, i) for i in ctx.recurring_due()],
            "next_up": [_brief(ctx, i) for i in startable[:PORTFOLIO_NEXT]],
            "stranded": ctx.stranded(),
        })
        out.append(row)
    return out


def _brief(ctx: views.Context, node_id: str) -> dict:
    node = ctx.node(node_id)
    rank = ctx.rank.get(node_id)
    return {"id": node_id, "title": node.get("title"), "kind": node.get("kind"), "lane": node.get("lane"),
            "state": ctx.state(node_id), "priority": rank.priority if rank else None,
            "unblocks": rank.unblocks if rank else 0, "due": node.get("due")}


def portfolio_text(rows: list[dict]) -> str:
    if not rows:
        return "No active roadmaps in the catalog; `roadmap catalog` lists every registered one."
    out = [f"Portfolio: {len(rows)} active roadmap(s); `roadmap --at <name> ready` for one roadmap's full list", ""]
    for row in rows:
        out.append(f"## {row['name']}: {row.get('title') or ''}")
        if row.get("problem"):
            out += [f"PROBLEM {row['problem']}", ""]
            continue
        asks = ", ".join(f"{who} {n}" for who, n in row["asks_by_who"].items())
        out.append(f"{row['open']} open of {row['nodes']}; {row['decisions_open']} decision(s) to make"
                   + (f"; asks waiting: {asks}" if asks else "") + f"; as of {row['today']}")
        if row["stranded"]:
            out.append("Stranded, reconcile first: " + " ".join(row["stranded"]))
        for label, items in (("In progress", row["in_progress"]), ("Recurring, due now", row["recurring_due"]),
                             ("Next up", row["next_up"])):
            if items:
                out.append(f"{label}:")
                out += [f"  {b['id']:<6} {b['title']}" + _tail(b) for b in items]
        out.append("")
    return "\n".join(out).rstrip()


def _tail(brief: dict) -> str:
    bits = [f"[{brief['lane']}]"]
    if brief.get("priority") and brief["priority"] != "P2":
        bits.append(brief["priority"])
    if brief.get("unblocks"):
        bits.append(f"unblocks {brief['unblocks']}")
    if brief.get("due"):
        bits.append(f"due {brief['due']}")
    return "  " + " | ".join(bits)


def check_all(catalog: Catalog, today: date | None, strict: bool) -> tuple[list[str], bool]:
    """Check every active roadmap, views included; returns report lines and whether all passed."""
    lines, ok = [], True
    for name in catalog.active():
        opened = open_one(catalog, name, today)
        if opened.problem:
            lines.append(f"{name}: PROBLEM {opened.problem}")
            ok = False
            continue
        issues = checker.check(opened.ctx.roadmap, opened.ctx.today)
        errors = [i for i in issues if i.level == "error"]
        warnings = [i for i in issues if i.level == "warning"]
        lines.append(f"{name}: {len(opened.ctx.roadmap.nodes)} nodes, {len(errors)} error(s), {len(warnings)} warning(s)")
        lines += ["  " + i.line() for i in errors + (warnings if strict else [])]
        ok = ok and not errors and not (strict and warnings)
    if not lines:
        lines.append("No active roadmaps in the catalog.")
    return lines, ok
