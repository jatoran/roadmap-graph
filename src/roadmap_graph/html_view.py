"""The human view: one self-contained HTML page with three views of the same lanes. The board has stages
as rows (how many steps stand before an item can move) and keeps finished items in a Done row; the flow
places every item, finished ones included, by its longest chain of needs, with decision branches drawn as
labeled dashed links; the list is a table. Each lane is a compact status column until opened into cards.
Search and filters dim what does not match rather than hiding it, and the detail drawer slides in over
the board without reflowing it."""
from __future__ import annotations

import html
import json
import os
import re
from pathlib import Path

from . import graph, links, markdown, recurrence
from .model import DEFAULT_PRIORITY, VIEWS_DIR, Roadmap, is_external
from .views import Context

STATE_STYLE = {
    "active": ("In progress", "▶"),
    "ready": ("Ready", "●"),
    "due": ("Due (recurring)", "↻"),
    "open": ("Decide now", "◆"),
    "stranded": ("Needs reconciling", "⚠"),
    "scheduled": ("Scheduled", "◷"),
    "waiting": ("Waiting on someone", "…"),
    "pending-decision": ("Waiting on a decision", "◇"),
    "blocked": ("Blocked", "■"),
    "done": ("Done", "✓"),
    "decided": ("Decided", "✓"),
    "not-taken": ("Branch not taken", "⤳"),
    "dropped": ("Dropped", "✕"),
}


def _href(roadmap: Roadmap, path: Path) -> str:
    return Path(os.path.relpath(path.resolve(), (roadmap.base / VIEWS_DIR).resolve())).as_posix()


def _notes(roadmap: Roadmap, path: Path) -> str:
    if not path.exists():
        return ""
    return markdown.to_html(path.read_text(encoding="utf-8"), path, roadmap.base / VIEWS_DIR)


def _opens(node: dict) -> str | None:
    if node.get("kind") != "recurring":
        return None
    opens = recurrence.window_opens(node)
    return opens.isoformat() if opens else None


def payload(ctx: Context) -> dict:
    rm = ctx.roadmap
    order = ctx.ordered(rm.nodes)
    steps = graph.steps(ctx.info)
    levels = graph.depth(rm)
    nodes = []
    for node_id in order:
        node = rm.nodes[node_id]
        info = ctx.info[node_id]
        unlocks = graph.option_unlocks(rm, node_id) if node.get("kind") == "decision" else {}
        effects = ctx.effects(node_id) if node.get("kind") == "decision" else {}
        refs = []
        for ref in node.get("refs") or []:
            target, _, anchor = ref.partition("#")
            refs.append({"label": ref, "href": _href(rm, rm.refs_root / target) + (f"#{anchor}" if anchor else "")})
        project = None
        if node.get("project"):
            project = {"label": node["project"], "href": _href(rm, rm.refs_root / node["project"])}
        rank = ctx.rank.get(node_id)
        nodes.append({
            "id": node_id,
            "kind": node.get("kind"),
            "title": node.get("title", ""),
            "lane": node.get("lane"),
            "state": info.state,
            "steps": steps.get(node_id),
            "level": levels.get(node_id, 0),
            "status": node.get("status"),
            "commitment": node.get("commitment", "committed"),
            "priority": node.get("priority"),
            "effective_priority": rank.priority if rank else None,
            "priority_via": rank.via if rank else None,
            "unblocks": rank.unblocks if rank else 0,
            "owner": node.get("owner"),
            "who": node.get("who"),
            "summary": node.get("summary", ""),
            "question": node.get("question"),
            "options": [{"key": o.get("key"), "label": o.get("label"), "note": o.get("note"),
                         "unlocks": unlocks.get(o.get("key"), []),
                         "cuts": (effects.get(o.get("key")) or {}).get("cuts", []),
                         "strands": (effects.get(o.get("key")) or {}).get("strands", [])} for o in node.get("options") or []],
            "chosen": node.get("chosen"),
            "answer": node.get("answer"),
            "recommendation": node.get("recommendation"),
            "decided_on": node.get("decided_on"),
            "decided_by": node.get("decided_by"),
            "revisit": node.get("revisit"),
            "next": node.get("next"),
            "done_when": node.get("done_when"),
            "not_before": node.get("not_before"),
            "due": node.get("due"),
            "every": recurrence.describe(node.get("every")) if node.get("kind") == "recurring" else None,
            "opens": _opens(node),
            "last_done": node.get("last_done"),
            "sent_on": node.get("sent_on"),
            "done": node.get("done"),
            "dropped": node.get("dropped"),
            "created_on": node.get("created_on"),
            "updated_on": node.get("updated_on"),
            "finished_on": graph.finished_on(rm.nodes, ctx.info, node_id),
            "needs": node.get("needs") or [],
            "when": node.get("when") or [],
            "unmet": info.unmet,
            "pending": info.pending,
            "dead": [{"id": n, "why": ctx.why_dead(n)} for n in info.dead],
            "dependents": ctx.reverse.get(node_id, []),
            "families": node.get("families") or [],
            "tags": node.get("tags") or [],
            "project": project,
            "refs": refs,
            "notes": _notes(rm, rm.notes_path(node_id)),
        })
    return {
        "nodes": nodes,
        "lanes": [{"key": l["key"], "title": l["title"], "summary": l["summary"],
                   "notes": _notes(rm, rm.lane_notes_path(l["key"]))} for l in rm.lanes],
        "families": {k: {"title": v["title"], "summary": v["summary"], "notes": _notes(rm, rm.family_notes_path(k))}
                     for k, v in sorted(rm.families.items())},
        "tags": dict(sorted(rm.tags.items())),
        "parties": dict(sorted(rm.parties.items())),
        "states": {k: {"label": STATE_STYLE[k][0], "icon": STATE_STYLE[k][1], "help": graph.STATE_HELP[k]} for k in graph.STATES},
        "default_priority": DEFAULT_PRIORITY,
        "external": _external(ctx),
        # browser storage per roadmap, keyed by its title: views never depend on the catalog, so registering
        # or renaming a catalog entry leaves them current
        "store": "roadmap-graph:" + re.sub(r"[^a-z0-9]+", "-", rm.title.lower()).strip("-") + ":",
        "notes": _notes(rm, rm.global_notes_path()),
    }


def _external(ctx: Context) -> dict:
    """Each need on another roadmap: its title and state there, and a link to that roadmap's page."""
    out = {}
    views_dir = ctx.roadmap.base / VIEWS_DIR
    for node in ctx.roadmap.nodes.values():
        for ref in node.get("needs") or []:
            if is_external(ref) and ref not in out:
                found = graph.external(ctx.roadmap, ref)
                out[ref] = {"title": found.title, "state": found.state, "problem": found.problem,
                            "href": links.relative_href(found.href, views_dir) if found.href else None}
    return dict(sorted(out.items()))


def render(ctx: Context) -> str:
    data = json.dumps(payload(ctx), ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return TEMPLATE.replace("__TITLE__", html.escape(ctx.roadmap.title)).replace("__DATA__", data)


TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<link rel="icon" href="data:,">
<script>
try { const t = localStorage.getItem("roadmap-graph-theme"); if (t === "light" || t === "dark") document.documentElement.dataset.theme = t; } catch (e) {}
</script>
<style>
:root {
  color-scheme: light;
  --page: #f9f9f7; --surface: #fcfcfb; --card: #ffffff; --band: #f2f1ed; --now: #eef4fc;
  --ink: #0b0b0b; --ink-2: #52514e; --muted: #77756f;
  --grid: #e1e0d9; --border: rgba(11,11,11,0.12); --edge: #a9a7a0; --trace: #3d3c39; --focus: #2a78d6; --link: #1d62b5;
  --st-active: #1b4f9c; --st-active-ink: #ffffff; --st-ready: #2a78d6; --st-open: #c2378a; --st-pending: #d98fd0;
  --st-waiting: #fab219; --st-blocked: #dc6a3f; --st-done: #0ca30c; --st-scheduled: #898781; --st-closed: #b5b3ac;
  --st-stranded: #8f3110; --st-due: #0b8fa0;
  --gutter: 118px; --col-over: 112px; --col-mini: 90px; --col-open: 400px; --col-open-max: 520px; --node-min: 118px;
  font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) {
    color-scheme: dark;
    --page: #0d0d0d; --surface: #1a1a19; --card: #232321; --band: #151514; --now: #16202c;
    --ink: #f0efec; --ink-2: #c3c2b7; --muted: #9a988f;
    --grid: #2c2c2a; --border: rgba(255,255,255,0.12); --edge: #5f5e58; --trace: #d6d5ce; --focus: #3987e5; --link: #7fb3f0;
    --st-active: #8fbff5; --st-active-ink: #0d0d0d; --st-ready: #3987e5; --st-open: #d4519d; --st-pending: #d78ad0;
    --st-waiting: #fab219; --st-blocked: #e07a50; --st-done: #0ca30c; --st-scheduled: #9a988f; --st-closed: #5f5e58;
    --st-stranded: #ffc4a3; --st-due: #35bccc;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --page: #0d0d0d; --surface: #1a1a19; --card: #232321; --band: #151514; --now: #16202c;
  --ink: #f0efec; --ink-2: #c3c2b7; --muted: #9a988f;
  --grid: #2c2c2a; --border: rgba(255,255,255,0.12); --edge: #5f5e58; --trace: #d6d5ce; --focus: #3987e5; --link: #7fb3f0;
  --st-active: #8fbff5; --st-active-ink: #0d0d0d; --st-ready: #3987e5; --st-open: #d4519d; --st-pending: #d78ad0;
  --st-waiting: #fab219; --st-blocked: #e07a50; --st-done: #0ca30c; --st-scheduled: #9a988f; --st-closed: #5f5e58;
  --st-stranded: #ffc4a3; --st-due: #35bccc;
}
* { box-sizing: border-box; }
html, body { margin: 0; height: 100%; background: var(--page); color: var(--ink); }
body { display: flex; flex-direction: column; font-size: 14px; }
button { font: inherit; color: inherit; }
.s-active { --c: var(--st-active); } .s-ready { --c: var(--st-ready); } .s-open { --c: var(--st-open); } .s-due { --c: var(--st-due); }
.s-scheduled { --c: var(--st-scheduled); } .s-waiting { --c: var(--st-waiting); } .s-pending-decision { --c: var(--st-pending); }
.s-blocked { --c: var(--st-blocked); } .s-stranded { --c: var(--st-stranded); } .s-done, .s-decided { --c: var(--st-done); } .s-not-taken, .s-dropped { --c: var(--st-closed); }
.icon { color: var(--c, var(--ink-2)); font-size: 12px; line-height: 1; }

header { padding: 12px 16px 10px; border-bottom: 1px solid var(--grid); background: var(--surface); }
.titlebar { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; }
h1 { font-size: 18px; margin: 0; font-weight: 650; }
.sub { color: var(--ink-2); font-size: 13px; }
.titlebar .theme { margin-left: auto; }
.controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 10px; }
.pop { position: relative; }
.menu { position: absolute; top: calc(100% + 4px); left: 0; z-index: 40; min-width: 250px; background: var(--card); border: 1px solid var(--border);
  border-radius: 8px; box-shadow: 0 8px 26px rgba(0,0,0,0.18); padding: 6px; }
.menu[hidden] { display: none; }
.theme .menu { left: auto; right: 0; min-width: 140px; }
.theme .menu button { display: block; width: 100%; text-align: left; border: 0; background: none; padding: 6px 10px; border-radius: 5px; font-size: 13px; cursor: pointer; }
.theme .menu button:hover { background: var(--band); }
.theme .menu button[aria-pressed="true"] { font-weight: 650; }
.theme .menu button[aria-pressed="true"]::after { content: " ✓"; color: var(--ink-2); }
.iconbtn { width: 32px; height: 32px; border: 1px solid var(--border); border-radius: 50%; background: var(--card); font-size: 16px; line-height: 1; cursor: pointer; }
.iconbtn:hover { border-color: var(--ink-2); }
.dd::after { content: " ▾"; color: var(--ink-2); }
.mtop { display: flex; gap: 6px; padding: 2px 2px 6px; border-bottom: 1px solid var(--grid); margin-bottom: 4px; }
.mbtn { border: 1px solid var(--border); background: var(--card); border-radius: 5px; padding: 3px 9px; font-size: 12.5px; cursor: pointer; }
.mbtn:hover { border-color: var(--ink-2); }
.mhead { font-size: 11.5px; color: var(--ink-2); text-transform: uppercase; letter-spacing: 0.04em; padding: 8px 6px 2px; }
.srow { display: flex; align-items: center; gap: 6px; padding: 2px 4px; border-radius: 5px; }
.srow:hover, .srow:focus-within { background: var(--band); }
.srow label { flex: 1; display: flex; align-items: center; gap: 7px; font-size: 13px; padding: 3px 2px; cursor: pointer; }
.srow .n { margin-left: auto; color: var(--ink-2); font-variant-numeric: tabular-nums; font-size: 12px; }
.srow .only { border: 0; background: none; color: var(--link); font-size: 12px; padding: 2px 4px; cursor: pointer; opacity: 0; }
.srow:hover .only, .srow:focus-within .only { opacity: 1; }
.controls input[type=search], .controls select { font: inherit; font-size: 13px; padding: 5px 8px; border: 1px solid var(--border);
  border-radius: 6px; background: var(--card); color: var(--ink); }
.controls input[type=search] { width: 230px; }
.controls label { color: var(--ink-2); font-size: 13px; display: inline-flex; gap: 5px; align-items: center; }
.btn { font-size: 13px; padding: 5px 10px; border: 1px solid var(--border); border-radius: 6px; background: var(--card); cursor: pointer; }
.btn:hover { border-color: var(--ink-2); }
.seg { display: inline-flex; border: 1px solid var(--border); border-radius: 6px; overflow: hidden; }
.seg button { font-size: 13px; padding: 5px 10px; border: 0; background: var(--card); cursor: pointer; }
.seg button + button { border-left: 1px solid var(--border); }
.seg button[aria-selected="true"] { background: var(--band); font-weight: 600; }
.legend { display: flex; flex-wrap: wrap; gap: 14px; align-items: center; color: var(--ink-2); font-size: 12px; margin-top: 8px; }
.legend .dot { cursor: default; --c: var(--ink-2); }
.lg-branch { display: inline-block; width: 22px; border-top: 1.5px dashed var(--edge); vertical-align: middle; }

main { flex: 1; display: flex; min-height: 0; position: relative; overflow: hidden; }
#boardView, #listView { flex: 1; overflow: auto; min-width: 0; }
#boardView { background: var(--surface); }
.board { display: grid; position: relative; align-content: start; min-height: 100%; }
.corner, .lhead { position: sticky; top: 0; background: var(--surface); border-bottom: 1px solid var(--grid); }
.corner { left: 0; z-index: 6; border-right: 1px solid var(--grid); padding: 10px; color: var(--ink-2); font-size: 12px; line-height: 1.5; }
.lhead { z-index: 5; padding: 8px 8px 10px; border-left: 1px solid var(--grid); cursor: pointer; display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.lhead:hover { background: var(--band); }
.lhead.m-open { background: var(--card); cursor: default; box-shadow: inset 0 3px 0 var(--focus); }
.ltoggle { display: flex; align-items: flex-start; gap: 6px; border: 0; background: none; padding: 0; text-align: left; cursor: pointer; width: 100%; }
.ltoggle .lt { flex: 1; min-width: 0; font-weight: 650; font-size: 13px; line-height: 1.3; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; hyphens: auto; overflow-wrap: break-word; }
.m-mini .ltoggle .lt { font-size: 11.5px; -webkit-line-clamp: 4; }
.m-mini .chev { display: none; }
.m-open .ltoggle .lt { font-size: 14px; }
.chev { flex: none; width: 18px; height: 18px; border: 1px solid var(--border); border-radius: 4px; display: grid; place-items: center;
  font-size: 13px; line-height: 1; color: var(--ink-2); background: var(--card); }
.bar { display: flex; gap: 2px; height: 7px; }
.bar .seg { border-radius: 2px; background: var(--c); min-width: 3px; }
.bar.empty { background: var(--grid); border-radius: 2px; }
.lsum { margin: 0; font-size: 12px; color: var(--ink-2); line-height: 1.4; }
.m-over .lsum { display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; overflow: hidden; }
.m-open .lsum { font-size: 12.5px; }
button.lsum { border: 0; background: none; padding: 0; text-align: left; cursor: pointer; }
button.lsum:hover { color: var(--ink); text-decoration: underline; }
.ref { border: 0; background: none; color: var(--link); padding: 0; cursor: pointer; text-align: left; font-size: 12.5px; }
.rlabel { position: sticky; left: 0; z-index: 4; background: var(--surface); border-right: 1px solid var(--grid); border-bottom: 1px solid var(--grid);
  padding: 10px 10px; display: flex; flex-direction: column; gap: 2px; }
.rlabel strong { font-size: 13.5px; }
.rlabel .rs { font-size: 11.5px; color: var(--ink-2); line-height: 1.35; }
.rlabel .rn { font-size: 11.5px; color: var(--ink-2); font-variant-numeric: tabular-nums; }
.alt { background: var(--band); }
.rlabel.alt { background: var(--band); }
.now { background: var(--now); }
.rlabel.now { background: var(--now); box-shadow: inset 3px 0 0 var(--focus); }
.cell { padding: 8px; border-left: 1px solid var(--grid); border-bottom: 1px solid var(--grid); min-width: 0; }
.dots { display: flex; flex-wrap: wrap; gap: 5px; }
.dot { position: relative; z-index: 2; display: inline-block; vertical-align: -2px; width: 13px; height: 13px; padding: 0; border: 0; border-radius: 3px; background: var(--c); cursor: pointer; flex: none; }
.dot.k-ask { border-radius: 50%; }
.dot.k-decision { transform: rotate(45deg) scale(0.86); border-radius: 2px; }
.dot.k-milestone { border-radius: 50%; background: var(--card); box-shadow: inset 0 0 0 3.5px var(--c); }
.dot.k-recurring { border-radius: 3px; background: radial-gradient(circle, var(--card) 0 2.2px, var(--c) 2.8px); }
.dot.s-not-taken, .dot.s-dropped, .dot.s-scheduled { background: transparent; box-shadow: inset 0 0 0 2px var(--c); }
.dot.s-active { box-shadow: 0 0 0 2px var(--surface), 0 0 0 3.5px var(--c); }
.dot.s-stranded { outline: 1.5px dashed var(--c); outline-offset: 1.5px; }
.dot:hover { box-shadow: 0 0 0 2px var(--surface), 0 0 0 3.5px var(--ink-2); }
.dot.k-milestone:hover { box-shadow: inset 0 0 0 3.5px var(--c), 0 0 0 2px var(--surface), 0 0 0 3.5px var(--ink-2); }
.nodes { display: grid; grid-template-columns: repeat(auto-fill, minmax(var(--node-min), 1fr)); gap: 7px 6px; }
.node { position: relative; z-index: 2; display: block; width: 100%; min-width: 0; height: 40px; padding: 4px 7px 4px 8px; text-align: left; cursor: pointer;
  background: color-mix(in srgb, var(--c) 17%, var(--card)); border: 1px solid color-mix(in srgb, var(--c) 45%, var(--card));
  border-left: 3px solid var(--c); border-radius: 5px; }
.node .nt { font-size: 11.5px; line-height: 15px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
.node:hover { border-color: var(--ink-2); border-left-color: var(--c); }
.node.s-active { background: var(--c); border-color: var(--c); color: var(--st-active-ink); font-weight: 600; }
.node.s-scheduled { background: var(--card); border-style: dashed; border-left-style: solid; }
.node.s-stranded { border: 1.5px dashed var(--c); border-left: 4px solid var(--c); }
.node.k-ask { border-radius: 12px; padding-left: 9px; }
.node.k-milestone { border-radius: 14px; border-width: 2px; border-left-width: 2px; border-color: var(--c); font-weight: 600; padding-left: 9px; }
.node.k-decision::after { content: ""; position: absolute; top: 4px; right: 4px; width: 6px; height: 6px; background: var(--c); transform: rotate(45deg); }
.node.k-decision .nt { margin-right: 8px; }
.node.k-recurring .nt::before { content: "↻ "; }
.node.s-dropped .nt, .node.s-not-taken .nt { color: var(--muted); text-decoration: line-through; }
.donecount { border: 1px dashed var(--border); background: none; border-radius: 999px; padding: 2px 9px; font-size: 12px; color: var(--ink-2); cursor: pointer; }
.donecount:hover { border-color: var(--ink-2); color: var(--ink); }
.sel { outline: 2.5px solid var(--focus); outline-offset: 2px; }
.dot.sel { outline-offset: 3px; }
.dimming [data-id].fade { opacity: 0.18; }
.dimming .cell [data-id].fade:hover { opacity: 0.65; }
.board [data-id].hit { filter: drop-shadow(0 0 1px var(--focus)) drop-shadow(0 0 3px var(--focus)); }
.lhits { font-size: 11px; line-height: 1.2; color: var(--link); font-weight: 600; }
.donecount.hit-count { border-color: var(--focus); color: var(--ink); }
#drawerSpace { position: absolute; top: 0; left: 0; width: 1px; height: 1px; visibility: hidden; pointer-events: none; display: none; }
#links { position: absolute; left: 0; top: 0; pointer-events: none; z-index: 1; overflow: visible; }
#links .link { fill: none; stroke: var(--edge); stroke-width: 1; opacity: 0.55; }
#links .link.on { stroke: var(--trace); stroke-width: 1.6; opacity: 0.9; }
#links .link.branch { stroke-dasharray: 5 3; }
#links .link.faint { opacity: 0.18; }
#links .blabel { font-size: 10px; fill: var(--ink-2); paint-order: stroke; stroke: var(--surface); stroke-width: 3px; stroke-linejoin: round; }
#links .blabel.on { fill: var(--ink); font-weight: 600; }
:focus-visible { outline: 2.5px solid var(--focus); outline-offset: 2px; }

#tip { position: fixed; z-index: 50; right: calc(16px + var(--drawer-offset, 0px)); bottom: 16px; width: 400px; max-width: calc(100vw - 32px);
  background: var(--card); border: 1px solid var(--border); border-radius: 8px;
  box-shadow: 0 6px 22px rgba(0,0,0,0.18); padding: 10px 13px; font-size: 15.5px; line-height: 1.45; pointer-events: none; }
#tip strong { font-size: 16.5px; }
#tip[hidden] { display: none; }
#tip .tl { color: var(--ink-2); margin-top: 2px; }
#tip .tid { color: var(--ink-2); font-weight: 400; }
#tip .ts { color: var(--ink-2); margin-top: 4px; }

.list { border-collapse: collapse; width: 100%; font-size: 13px; }
.list th, .list td { text-align: left; padding: 6px 10px; border-bottom: 1px solid var(--grid); vertical-align: top; }
.list th { position: sticky; top: 0; background: var(--surface); color: var(--ink-2); font-weight: 600; z-index: 1; }
.list tr.lane-row td { background: var(--band); font-weight: 650; }
.list tr.item { cursor: pointer; }
.list tr.item:hover td { background: var(--band); }
.list tr.fade td { opacity: 0.35; }
.list tr.hit td:first-child { box-shadow: inset 3px 0 0 var(--focus); }
.list tr.sel { outline: none; }
.list tr.sel td { background: var(--now); }
.list td.id { font-weight: 700; white-space: nowrap; }
.state { display: inline-flex; align-items: center; gap: 5px; white-space: nowrap; color: var(--ink-2); }

aside { position: absolute; top: 0; right: 0; bottom: 0; z-index: 30; width: 430px; max-width: 92vw; border-left: 1px solid var(--grid);
  background: var(--surface); overflow: auto; padding: 14px 16px 24px; box-shadow: -10px 0 28px rgba(0,0,0,0.14);
  transform: translateX(calc(100% + 32px)); visibility: hidden; transition: transform 0.2s ease, visibility 0s linear 0.2s; }
aside.open { transform: none; visibility: visible; transition: transform 0.2s ease, visibility 0s; }
@media (prefers-reduced-motion: reduce) { aside, aside.open { transition: none; } }
aside h2 { margin: 0 0 4px; font-size: 16px; line-height: 1.35; }
aside .close { float: right; border: 1px solid var(--border); background: var(--card); border-radius: 6px; padding: 2px 9px; cursor: pointer; margin-left: 8px; }
aside .meta { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 10px; }
aside .tagchip { border: 1px solid var(--border); border-radius: 999px; padding: 1px 8px; font-size: 12px; color: var(--ink-2); background: none; }
aside button.tagchip { cursor: pointer; }
aside button.tagchip:hover { border-color: var(--ink-2); }
aside .acts { display: flex; flex-wrap: wrap; gap: 6px; margin: 4px 0 6px; }
aside h3 { font-size: 12px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--ink-2); margin: 16px 0 6px; }
aside p { margin: 0 0 8px; line-height: 1.5; }
aside ul { margin: 0 0 8px; padding-left: 18px; }
aside li { margin: 2px 0; line-height: 1.45; }
aside a { color: var(--link); }
aside .ref { font-size: inherit; }
aside .opt { border: 1px solid var(--border); border-radius: 6px; padding: 6px 8px; margin: 0 0 6px; }
aside .opt.chosen { border-color: var(--st-done); }
aside .notes { border-top: 1px solid var(--grid); margin-top: 14px; padding-top: 6px; }
aside .notes table { border-collapse: collapse; font-size: 12.5px; margin: 6px 0; }
aside .notes th, aside .notes td { border: 1px solid var(--grid); padding: 3px 6px; text-align: left; }
aside pre { background: var(--band); padding: 8px; overflow: auto; font-size: 12px; }
aside code { font-size: 12px; }
.empty { padding: 30px; color: var(--ink-2); }
@media (forced-colors: active) {
  .dot, .bar .seg { forced-color-adjust: none; }
  .card { border-left-color: CanvasText; }
}
@media (prefers-reduced-motion: no-preference) { #boardView { scroll-behavior: smooth; } }
</style>
</head>
<body>
<header>
  <div class="titlebar">
    <h1>__TITLE__</h1>
    <span class="sub" id="sub"></span>
    <div class="pop theme">
      <button class="iconbtn" id="themeBtn" type="button" aria-haspopup="true" aria-expanded="false" aria-controls="themeMenu"></button>
      <div class="menu" id="themeMenu" role="group" aria-label="Theme" hidden>
        <button type="button" data-theme-choice="system">System</button>
        <button type="button" data-theme-choice="light">Light</button>
        <button type="button" data-theme-choice="dark">Dark</button>
      </div>
    </div>
  </div>
  <div class="controls">
    <input type="search" id="q" placeholder="Search id, title, summary  ( / )" aria-label="Search">
    <div class="pop">
      <button class="btn dd" id="stateBtn" type="button" aria-haspopup="true" aria-expanded="false" aria-controls="stateMenu">States: <span id="stateSummary"></span></button>
      <div class="menu states" id="stateMenu" role="group" aria-label="States" hidden>
        <div class="mtop"><button type="button" class="mbtn" id="stateAll">Select all</button><button type="button" class="mbtn" id="stateReset">Reset</button></div>
        <div id="stateList"></div>
      </div>
    </div>
    <select id="family" aria-label="Family"><option value="">All families</option></select>
    <select id="tag" aria-label="Tag"><option value="">All tags</option></select>
    <button class="btn" id="resetAll" type="button" title="Search, states, family, tag, finished items and links back to their defaults">Reset</button>
    <label>Links <select id="linkMode"><option value="all">every link</option><option value="open">in open lanes</option><option value="trace">only when tracing</option></select></label>
    <button class="btn" id="openAll" type="button">Open all lanes</button>
    <button class="btn" id="closeAll" type="button">Fold all lanes</button>
    <div class="seg" role="tablist" aria-label="View">
      <button role="tab" type="button" data-view="board" aria-selected="false" title="Stages from what can move now; finished items in a Done row">Board</button>
      <button role="tab" type="button" data-view="flow" aria-selected="true" title="Everything in dependency order, finished items in place, decision branches drawn">Flow</button>
      <button role="tab" type="button" data-view="list" aria-selected="false" title="A table">List</button>
    </div>
  </div>
  <div class="legend" aria-label="Legend">
    <span><span class="dot" aria-hidden="true"></span> work</span>
    <span><span class="dot k-decision" aria-hidden="true"></span> decision</span>
    <span><span class="dot k-ask" aria-hidden="true"></span> ask</span>
    <span><span class="dot k-milestone" aria-hidden="true"></span> milestone</span>
    <span><span class="dot k-recurring" aria-hidden="true"></span> recurring</span>
    <span><span class="lg-branch" aria-hidden="true"></span> branch of a decision</span>
  </div>
</header>
<main>
  <section id="boardView" aria-label="Roadmap board"><div id="board" class="board"></div></section>
  <section id="listView" hidden aria-label="List"></section>
  <aside id="panel" aria-live="polite" inert></aside>
</main>
<div id="tip" role="tooltip" hidden></div>
<script id="roadmap-data" type="application/json">__DATA__</script>
<script>
(() => {
  "use strict";
  const DATA = JSON.parse(document.getElementById("roadmap-data").textContent);
  const NODES = DATA.nodes;
  const BY = new Map(NODES.map(n => [n.id, n]));
  const LANES = DATA.lanes;
  const LANE_BY = new Map(LANES.map(l => [l.key, l]));
  const ORDER = new Map(NODES.map((n, i) => [n.id, i]));
  const STATES = DATA.states;
  const STATE_ORDER = Object.keys(STATES);
  const STATE_RANK = new Map(STATE_ORDER.map((k, i) => [k, i]));
  const CLOSED = new Set(["done", "decided", "not-taken", "dropped"]);
  const BAR_ORDER = ["done", "decided", "active", "ready", "due", "open", "stranded", "scheduled", "waiting", "pending-decision", "blocked", "not-taken", "dropped"];
  const OPEN_KEY = DATA.store + "open-lanes";
  const SVGNS = "http://www.w3.org/2000/svg";
  const $ = sel => document.querySelector(sel);

  function loadOpen() {
    try { const v = JSON.parse(localStorage.getItem(OPEN_KEY) || "[]"); return new Set(v.filter(k => LANE_BY.has(k))); } catch (e) { return new Set(); }
  }
  function saveOpen() { try { localStorage.setItem(OPEN_KEY, JSON.stringify([...ui.open])); } catch (e) {} }
  const DEFAULT_STATES = STATE_ORDER.filter(k => !CLOSED.has(k));
  // Every page opens in Flow with every link drawn; a different view or link mode lasts while the page is open.
  const DEFAULT_LINKS = "all", DEFAULT_VIEW = "flow";
  const ui = { q: "", family: "", tag: "", states: new Set(DEFAULT_STATES), showClosed: false,
    linkMode: DEFAULT_LINKS, view: DEFAULT_VIEW, open: loadOpen(), selected: null, hover: null };
  const isGrid = () => ui.view === "board" || ui.view === "flow";

  function h(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") e.className = v; else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) e.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    return e;
  }
  function s(tag, attrs) {
    const e = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v != null) e.setAttribute(k, v);
    return e;
  }
  function html(markup) { const t = document.createElement("template"); t.innerHTML = markup; return t.content; }
  const icon = state => h("span", { class: `icon s-${state}`, "aria-hidden": "true" }, STATES[state].icon);
  const stateBadge = state => h("span", { class: "state", title: STATES[state].help }, icon(state), STATES[state].label);
  const deps = n => n.needs.concat(n.when.map(w => w.decision));
  const party = key => (key && DATA.parties[key] ? DATA.parties[key].split(",")[0].trim() : key);
  const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + "s")}`;
  // "P1", or "P1 via OS78" when inherited from open work that waits on it; empty for the default priority
  const prio = n => n.effective_priority && n.effective_priority !== DATA.default_priority
    ? n.effective_priority + (n.priority_via ? " via " + n.priority_via : "") : "";
  const place = n =>`${STATES[n.state].label}, ${(LANE_BY.get(n.lane) || { title: n.lane }).title}, ${stage(n)}`;
  function stage(n) {
    if (CLOSED.has(n.state)) return STATES[n.state].label.toLowerCase();
    if (!n.steps) return "can move now";
    return n.steps === 1 ? "next, one step away" : `${n.steps} steps away`;
  }

  // ------------------------------------------------------------------ filtering: matches glow, the rest dims, nothing is hidden
  const isDefault = () => ui.states.size === DEFAULT_STATES.length && DEFAULT_STATES.every(k => ui.states.has(k));
  const statesActive = () => !isDefault();
  const filtering = () => !!(ui.q || ui.family || ui.tag || statesActive());
  const closedShown = () => ui.showClosed || (statesActive() && [...ui.states].some(k => CLOSED.has(k)));
  const hit = n => matches(n) && (!statesActive() || ui.states.has(n.state));
  function matches(n) {
    if (ui.family && !n.families.includes(ui.family)) return false;
    if (ui.tag && !n.tags.includes(ui.tag)) return false;
    if (ui.q) {
      const hay = [n.id, n.title, n.summary, n.next, n.question, n.answer, n.who, n.owner].filter(Boolean).join(" ").toLowerCase();
      if (!hay.includes(ui.q)) return false;
    }
    return true;
  }
  // What each view lays out: the flow shows everything in order; the board keeps finished items in its Done
  // row until they are asked for; the list adds finished items that match a search.
  const laidOut = n => ui.view === "flow" || !CLOSED.has(n.state) || closedShown() || (ui.view === "list" && filtering() && hit(n));
  const rowOf = n => ui.view === "flow" ? String(n.level || 0) : CLOSED.has(n.state) ? "closed" : String(n.steps || 0);
  const byState = (a, b) => STATE_RANK.get(a.state) - STATE_RANK.get(b.state) || ORDER.get(a.id) - ORDER.get(b.id);
  const byOrder = (a, b) => ORDER.get(a.id) - ORDER.get(b.id);

  // ------------------------------------------------------------------ the board
  function laneStats(lane) {
    const items = NODES.filter(n => n.lane === lane.key);
    const counts = {};
    for (const n of items) counts[n.state] = (counts[n.state] || 0) + 1;
    const done = (counts.done || 0) + (counts.decided || 0);
    const gone = (counts["not-taken"] || 0) + (counts.dropped || 0);
    const hits = filtering() ? items.filter(hit).length : null;
    return { items, counts, done, gone, open: items.length - done - gone, hits };
  }
  function countsText(counts) {
    return BAR_ORDER.filter(k => counts[k]).map(k => `${counts[k]} ${STATES[k].label.toLowerCase()}`).join(", ") || "nothing";
  }
  function bar(counts) {
    const total = Object.values(counts).reduce((a, b) => a + b, 0);
    const el = h("div", { class: "bar" + (total ? "" : " empty"), role: "img", "aria-label": countsText(counts), title: countsText(counts) });
    for (const k of BAR_ORDER) if (counts[k]) el.append(h("span", { class: `seg s-${k}`, style: `flex-grow:${counts[k]}` }));
    return el;
  }
  function laneHead(lane, mode, st) {
    const isOpen = mode === "open";
    const head = h("div", { class: `lhead m-${mode}`, "data-lane": lane.key });
    head.append(h("button", { class: "ltoggle", type: "button", "data-toggle": lane.key, "aria-expanded": String(isOpen),
      title: isOpen ? "Fold this lane" : "Open this lane" },
      h("span", { class: "lt" }, lane.title), h("span", { class: "chev", "aria-hidden": "true" }, isOpen ? "−" : "+")));
    head.append(bar(st.counts));
    if (st.hits != null) head.append(h("span", { class: "lhits", title: `${plural(st.hits, "item")} in this lane match the filters` },
      st.hits ? `${st.hits} match` : "no match"));
    if (mode === "over") head.append(h("p", { class: "lsum", title: lane.summary }, lane.summary));
    else if (isOpen && lane.notes) head.append(h("button", { class: "lsum", type: "button", "data-lane-notes": lane.key, title: "Read the lane's notes" }, lane.summary));
    else if (isOpen) head.append(h("p", { class: "lsum" }, lane.summary));
    return head;
  }
  function rowLabel(row, count, cls) {
    return h("div", { class: "rlabel" + cls }, h("strong", {}, row.title), h("span", { class: "rs" }, row.sub),
      h("span", { class: "rn" }, plural(count, "item")));
  }
  function dot(n) {
    return h("button", { class: `dot s-${n.state} k-${n.kind}`, type: "button", "data-id": n.id, "aria-label": `${n.id} ${n.title}: ${place(n)}` });
  }
  function node(n) {
    const kind = n.kind === "work" ? "" : (n.kind === "ask" ? `ask of ${party(n.who)}, ` : `${n.kind}, `);
    return h("button", { class: `node s-${n.state} k-${n.kind}`, type: "button", "data-id": n.id, "aria-label": `${n.title} (${n.id}): ${kind}${place(n)}` },
      h("span", { class: "nt" }, n.title));
  }
  function cell(lane, row, mode, items, closedCount, cls) {
    const c = h("div", { class: "cell" + cls, "data-lane": lane.key });
    if (row.key === "closed" && !closedShown()) {
      if (closedCount.done || closedCount.gone) {
        c.append(h("button", { class: "donecount" + (closedCount.hits ? " hit-count" : ""), type: "button", "data-show-closed": "1", title: "Show the finished items" },
          icon("done"), " ", closedCount.done ? `${closedCount.done} done` : "", closedCount.done && closedCount.gone ? " · " : "",
          closedCount.gone ? `${closedCount.gone} dropped` : "", closedCount.hits ? ` · ${closedCount.hits} match` : ""));
      }
      return c;
    }
    if (!items.length) return c;
    if (mode !== "open") {
      c.append(h("div", { class: "dots" }, items.map(dot)));
      return c;
    }
    c.append(h("div", { class: "nodes" }, items.map(node)));
    return c;
  }
  function rows(items) {
    if (ui.view === "flow") {
      const max = Math.max(0, ...items.map(n => n.level || 0));
      return Array.from({ length: max + 1 }, (_, k) => ({ key: String(k), title: `Level ${k}`,
        sub: k === 0 ? "needs nothing" : k === 1 ? "builds on level 0" : `builds on level ${k - 1} and earlier` }));
    }
    const out = [{ key: "closed", title: "Done", sub: closedShown() ? "done, decided or dropped" : "finished, per lane" }];
    const max = Math.max(-1, ...items.filter(n => !CLOSED.has(n.state)).map(n => n.steps || 0));
    for (let k = 0; k <= max; k++) {
      out.push({ key: String(k), title: k === 0 ? "Now" : k === 1 ? "Next" : `Step ${k}`,
        sub: k === 0 ? "in progress, ready, due or decidable" : k === 1 ? "waits only on Now" : `waits on ${k === 2 ? "Next" : "Step " + (k - 1)}` });
    }
    return out;
  }
  function renderBoard() {
    const board = $("#board");
    const flow = ui.view === "flow";
    board.replaceChildren();
    board.classList.toggle("flow", flow);
    const items = NODES.filter(laidOut);
    const lanes = LANES;
    const anyOpen = lanes.some(l => ui.open.has(l.key));
    const mode = l => ui.open.has(l.key) ? "open" : anyOpen ? "mini" : "over";
    // an opened lane grows only to about four cards a row and wraps the rest, never filling the whole width
    const width = { open: "minmax(var(--col-open), var(--col-open-max))", mini: "var(--col-mini)", over: "minmax(var(--col-over), 1fr)" };
    board.style.gridTemplateColumns = "var(--gutter) " + lanes.map(l => width[mode(l)]).join(" ");
    board.append(h("div", { class: "corner" }, flow ? "Order ↓" : "Stages ↓", h("br"), "Lanes →"));
    for (const l of lanes) board.append(laneHead(l, mode(l), laneStats(l)));
    let alt = false;
    for (const row of rows(items)) {
      const inRow = items.filter(n => rowOf(n) === row.key);
      let closedCount = null;
      if (!flow && row.key === "closed" && !closedShown()) {
        closedCount = new Map(lanes.map(l => [l.key, { done: 0, gone: 0, hits: 0 }]));
        for (const n of NODES) if (CLOSED.has(n.state) && closedCount.has(n.lane)) {
          const c = closedCount.get(n.lane);
          c[n.state === "done" || n.state === "decided" ? "done" : "gone"] += 1;
          if (filtering() && hit(n)) c.hits += 1;
        }
      } else if (!inRow.length) continue;
      const count = closedCount ? [...closedCount.values()].reduce((a, c) => a + c.done + c.gone, 0) : inRow.length;
      if (!count) continue;
      const cls = !flow && row.key === "0" ? " now" : alt ? " alt" : "";
      alt = !alt;
      board.append(rowLabel(row, count, cls));
      for (const l of lanes) {
        const mine = inRow.filter(n => n.lane === l.key).sort(flow ? byOrder : byState);
        board.append(cell(l, row, mode(l), mine, closedCount ? closedCount.get(l.key) : null, cls));
      }
    }
    board.append(s("svg", { id: "links", "aria-hidden": "true" }), h("div", { id: "drawerSpace", "aria-hidden": "true" }));
    applyHighlight();
  }

  // ------------------------------------------------------------------ tracing
  function related(id) {
    const out = new Set([id]);
    const up = [id];
    while (up.length) { const c = up.pop(); for (const t of deps(BY.get(c))) if (BY.has(t) && !out.has(t)) { out.add(t); up.push(t); } }
    const down = [id], seen = new Set([id]);
    while (down.length) { const c = down.pop(); for (const t of BY.get(c).dependents) if (!seen.has(t)) { seen.add(t); out.add(t); down.push(t); } }
    return out;
  }
  // Tracing (a hovered or selected item and its chain) wins over filtering, so connections show while filtered.
  function applyHighlight() {
    const focus = ui.hover || ui.selected;
    const rel = isGrid() && focus && BY.has(focus) ? related(focus) : null;
    const filt = filtering();
    for (const root of [$("#board"), $("#listView")]) {
      root.classList.toggle("dimming", !!rel || filt);
      root.querySelectorAll("[data-id]").forEach(e => {
        const n = BY.get(e.dataset.id);
        const isHit = filt && !!n && hit(n);
        e.classList.toggle("fade", rel ? !rel.has(e.dataset.id) : filt && !isHit);
        e.classList.toggle("hit", isHit);
        e.classList.toggle("sel", e.dataset.id === ui.selected);
      });
    }
    if (isGrid()) drawLinks(rel, filt);
    placeSpacer();
  }
  // The grid's own extent, never the links layer or the drawer spacer, which would grow it each time.
  function gridWidth(board) {
    let w = board.clientWidth;
    board.querySelectorAll(".lhead").forEach(e => { w = Math.max(w, e.offsetLeft + e.offsetWidth); });
    return w;
  }
  // While the drawer is open, a spacer past the grid's right edge lets the board scroll under the drawer
  // without changing the grid's width.
  function placeSpacer() {
    const sp = $("#drawerSpace");
    if (!sp) return;
    const open = panelOpen() && isGrid();
    sp.style.display = open ? "block" : "none";
    if (open) sp.style.left = (gridWidth($("#board")) + $("#panel").offsetWidth - 1) + "px";
  }
  function drawLinks(rel, filt) {
    const board = $("#board"), svg = $("#links");
    if (!svg) return;
    svg.replaceChildren();
    svg.setAttribute("width", 0); svg.setAttribute("height", 0);
    if (!rel && (ui.linkMode === "trace" || (ui.linkMode === "open" && !ui.open.size))) return;
    const W = gridWidth(board), H = board.scrollHeight;
    svg.setAttribute("width", W); svg.setAttribute("height", H); svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    const defs = s("defs");
    for (const [key, color] of [["arrow", "var(--edge)"], ["arrow-on", "var(--trace)"]]) {
      const m = s("marker", { id: key, viewBox: "0 0 8 8", refX: "7", refY: "4", markerWidth: "6", markerHeight: "6", orient: "auto-start-reverse" });
      m.append(s("path", { d: "M0,0 L8,4 L0,8 z", fill: color }));
      defs.append(m);
    }
    svg.append(defs);
    const base = board.getBoundingClientRect();
    const els = new Map();
    board.querySelectorAll(".cell [data-id]").forEach(e => els.set(e.dataset.id, e));
    const box = id => {
      const r = els.get(id).getBoundingClientRect();
      return { l: r.left - base.left, r: r.right - base.left, t: r.top - base.top, b: r.bottom - base.top, x: r.left - base.left + r.width / 2, y: r.top - base.top + r.height / 2 };
    };
    // While tracing, the traced chain is drawn strongly and on top; the links the link mode shows anyway stay,
    // faded like the items they join, so the rest of the graph keeps its shape.
    const back = [], front = [];
    for (const [id] of els) {
      const n = BY.get(id);
      const edges = n.needs.map(dep => ({ dep, branch: null })).concat(n.when.map(w => ({ dep: w.decision, branch: w.is.join(" / ") })));
      for (const { dep, branch } of edges) {
        if (!els.has(dep)) continue;
        const on = !!rel && rel.has(id) && rel.has(dep);
        const shown = ui.linkMode === "all" || (ui.linkMode === "open" && ui.open.has(n.lane) && ui.open.has(BY.get(dep).lane));
        if (!on && !shown) continue;
        const faint = rel ? !on : filt && !(hit(n) && hit(BY.get(dep)));
        const layer = on ? front : back;
        const a = box(dep), b = box(id);
        let d, label;
        if (b.t >= a.b + 6) {
          const dy = Math.max(18, (b.t - a.b) / 2);
          d = `M${a.x},${a.b} C${a.x},${a.b + dy} ${b.x},${b.t - dy} ${b.x},${b.t - 1}`;
          label = { x: b.x + 5, y: b.t - 5, anchor: "start" };
        } else {
          const right = b.x >= a.x;
          const x1 = right ? a.r : a.l, x2 = right ? b.l - 1 : b.r + 1, dx = Math.max(16, Math.abs(x2 - x1) / 2) * (right ? 1 : -1);
          d = `M${x1},${a.y} C${x1 + dx},${a.y} ${x2 - dx},${b.y} ${x2},${b.y}`;
          label = { x: x2 + (right ? -6 : 6), y: b.y - 6, anchor: right ? "end" : "start" };
        }
        layer.push(s("path", { class: "link" + (on ? " on" : "") + (branch ? " branch" : "") + (faint ? " faint" : ""), d,
          "marker-end": `url(#${on ? "arrow-on" : "arrow"})` }));
        if (branch && (on || (!faint && ui.open.has(n.lane)))) {
          const t = s("text", { class: "blabel" + (on ? " on" : ""), x: label.x, y: label.y, "text-anchor": label.anchor });
          t.textContent = branch;
          layer.push(t);
        }
      }
    }
    svg.append(...back, ...front);
  }

  // ------------------------------------------------------------------ tooltip
  const tip = $("#tip");
  function showTip(el) {
    const n = BY.get(el.dataset.id || el.dataset.goto);
    if (!n) return;
    const meta = [STATES[n.state].label, stage(n)];
    if (n.kind !== "work") meta.push(n.kind === "ask" ? "ask · " + party(n.who) : n.kind === "recurring" ? n.every : n.kind);
    if (n.kind === "recurring" && n.due) meta.push("due " + n.due);
    if (prio(n)) meta.push(prio(n));
    if (n.unblocks) meta.push("unblocks " + n.unblocks);
    const waits = n.pending.concat(n.unmet);
    tip.replaceChildren(...[h("strong", {}, n.title, " ", h("span", { class: "tid" }, n.id)), h("div", { class: "tl" }, icon(n.state), " ", meta.join(" · ")),
      n.dead.length ? h("div", { class: "tl" }, "Stranded by " + n.dead.map(d => d.id).join(", ")) : null,
      waits.length ? h("div", { class: "tl" }, "Needs " + waits.join(", ")) : null,
      n.summary ? h("div", { class: "ts" }, n.summary.length > 200 ? n.summary.slice(0, 197).trimEnd() + "…" : n.summary) : null].filter(Boolean));
    tip.hidden = false;
  }
  const hideTip = () => { tip.hidden = true; };

  // ------------------------------------------------------------------ the list
  function renderList() {
    const nodes = NODES.filter(laidOut).sort((a, b) => {
      const la = LANES.indexOf(LANE_BY.get(a.lane)), lb = LANES.indexOf(LANE_BY.get(b.lane));
      const ra = CLOSED.has(a.state) ? 1e6 : a.steps || 0, rb = CLOSED.has(b.state) ? 1e6 : b.steps || 0;
      return la - lb || ra - rb || byState(a, b);
    });
    const box = $("#listView");
    box.replaceChildren();
    if (!nodes.length) { box.append(h("div", { class: "empty" }, "Nothing to list.")); return; }
    const heads = ["ID", "State", "Stage", "Title", "Kind", "Priority", "Unblocks", "Waits on", "Owner", "Families"];
    const table = h("table", { class: "list" },
      h("thead", {}, h("tr", {}, heads.map(t => h("th", {}, t)))));
    const body = h("tbody");
    let lane = null;
    for (const n of nodes) {
      if (n.lane !== lane) {
        lane = n.lane;
        body.append(h("tr", { class: "lane-row" }, h("td", { colspan: heads.length }, LANE_BY.get(lane) ? LANE_BY.get(lane).title : lane)));
      }
      const waits = n.dead.map(d => "stranded by " + d.id).concat(n.pending.map(p => "decision " + p), n.unmet).join(", ");
      body.append(h("tr", { class: "item", tabindex: "0", "data-id": n.id },
        h("td", { class: "id" }, n.id), h("td", {}, stateBadge(n.state)), h("td", {}, stage(n)), h("td", {}, n.title),
        h("td", {}, n.kind === "ask" ? `ask · ${party(n.who)}` : n.kind === "recurring" ? `recurring · ${n.every}` : n.kind), h("td", {}, prio(n)), h("td", {}, n.unblocks ? String(n.unblocks) : ""),
        h("td", {}, waits || "–"), h("td", {}, party(n.owner || n.decided_by) || ""), h("td", {}, n.families.join(", "))));
    }
    table.append(body);
    box.append(table);
    applyHighlight();
  }

  // ------------------------------------------------------------------ the panel
  function refButton(id) {
    const n = BY.get(id);
    const x = !n && DATA.external[id];
    if (x) return h("span", {}, x.href ? h("a", { href: x.href, title: "In another roadmap" }, `${id} ${x.title}`) : id, " ",
      x.state ? stateBadge(x.state) : h("span", { class: "state", title: x.problem }, "unresolved"));
    if (!n) return h("span", {}, id);
    return h("span", {}, h("button", { class: "ref", type: "button", onclick: () => select(id) }, `${id} ${n.title}`), " ", stateBadge(n.state));
  }
  function openLanes(keys) {
    let changed = false;
    for (const k of keys) if (LANE_BY.has(k) && !ui.open.has(k)) { ui.open.add(k); changed = true; }
    if (changed) { saveOpen(); refresh(); }
  }
  const panelOpen = () => $("#panel").classList.contains("open");
  function openPanel() {
    const panel = $("#panel");
    panel.classList.add("open");
    panel.inert = false;
    panel.scrollTop = 0;
    document.body.style.setProperty("--drawer-offset", panel.offsetWidth + "px");
  }
  function toggleSelect(id) {
    if (id === ui.selected && panelOpen()) closePanel(); else select(id);
  }
  function select(id) {
    if (!BY.has(id)) return;
    const n = BY.get(id);
    ui.selected = id;
    if (!laidOut(n)) { ui.showClosed = true; refresh(); }
    try { history.replaceState(null, "", "#" + encodeURIComponent(id)); } catch (e) {}
    const panel = $("#panel");
    panel.replaceChildren();
    panel.append(h("button", { class: "close", type: "button", onclick: closePanel, "aria-label": "Close details" }, "Close"));
    panel.append(h("h2", {}, `${n.id} · ${n.title}`));
    const lane = LANE_BY.get(n.lane);
    const meta = h("div", { class: "meta" }, stateBadge(n.state), h("span", { class: "tagchip" }, n.kind), h("span", { class: "tagchip" }, stage(n)),
      h("button", { class: "tagchip", type: "button", title: "Open this lane", onclick: () => { openLanes([n.lane]); select(id); } }, lane ? lane.title : n.lane));
    if (n.commitment !== "committed") meta.append(h("span", { class: "tagchip" }, n.commitment));
    if (prio(n)) meta.append(h("span", { class: "tagchip", title: n.priority_via ? "Inherited from open work that waits on it" : "Its own priority" }, "priority " + prio(n)));
    if (n.unblocks) meta.append(h("span", { class: "tagchip", title: "Open items that wait on it, directly or through others" }, "unblocks " + n.unblocks));
    if (n.owner) meta.append(h("span", { class: "tagchip" }, "owner " + party(n.owner)));
    if (n.who) meta.append(h("span", { class: "tagchip" }, "asks " + party(n.who)));
    if (n.decided_by) meta.append(h("span", { class: "tagchip" }, "decided by " + party(n.decided_by)));
    panel.append(meta);
    const chainLanes = [...new Set([...related(id)].map(x => BY.get(x).lane))].filter(k => !ui.open.has(k));
    if (chainLanes.length && isGrid()) {
      panel.append(h("div", { class: "acts" }, h("button", { class: "btn", type: "button", onclick: () => { openLanes(chainLanes); select(id); } },
        `Open the ${plural(chainLanes.length, "folded lane")} its chain crosses`)));
    }
    panel.append(h("p", {}, n.summary));
    if (n.kind === "decision") {
      panel.append(h("h3", {}, "Question"), h("p", {}, n.question || ""));
      for (const o of n.options) {
        const box = h("div", { class: "opt" + (n.chosen === o.key ? " chosen" : "") },
          h("strong", {}, o.label), n.chosen === o.key ? " (chosen)" : (n.recommendation === o.key ? " (recommended)" : ""));
        if (o.note) box.append(h("div", { class: "sub" }, o.note));
        const refs = ids => ids.flatMap((u, i) => [i ? ", " : "", h("button", { class: "ref", type: "button", onclick: () => select(u) }, u)]);
        if (o.unlocks.length) box.append(h("div", {}, "Turns on: ", ...refs(o.unlocks)));
        if (o.cuts.length) box.append(h("div", {}, "Closes: ", ...refs(o.cuts)));
        if (o.strands.length) box.append(h("div", {}, icon("stranded"), " Would strand: ", ...refs(o.strands)));
        panel.append(box);
      }
      if (n.status === "decided" && n.options.length && !n.chosen) {
        panel.append(h("div", { class: "opt chosen" }, h("strong", {}, "None of these"), " (chosen: the answer says what was decided)"));
      }
      if (n.answer) panel.append(h("p", {}, h("strong", {}, "Answer: "), n.answer));
      if (n.decided_on) panel.append(h("p", {}, "Decided " + n.decided_on));
      if (n.revisit) panel.append(h("p", {}, "Revisit: " + n.revisit));
    }
    const dates = [n.created_on && `Created ${n.created_on}`, n.updated_on && `updated ${n.updated_on}`,
      n.kind === "milestone" && n.finished_on && `finished ${n.finished_on} with its last need`].filter(Boolean).join(" · ");
    const recurs = n.kind === "recurring" && n.every ? n.every[0].toUpperCase() + n.every.slice(1) + (n.opens ? `; the next occurrence opens ${n.opens}` : "") : null;
    const last = n.last_done && `${n.last_done.on}${n.last_done.due ? " (the occurrence due " + n.last_done.due + ")" : ""}: ${n.last_done.evidence}`;
    const facts = [["Recurs", recurs], ["Next", n.next], ["Done when", n.done_when], ["Not before", n.not_before],
      [n.kind === "recurring" ? "Next due" : "Due", n.due], ["Last done", last], ["Sent", n.sent_on],
      ["Done", n.done && `${n.done.on}: ${n.done.evidence}`], ["Dropped", n.dropped && `${n.dropped.on}: ${n.dropped.reason}`],
      ["Dates", dates]];
    for (const [k, v] of facts) if (v) panel.append(h("h3", {}, k), h("p", {}, v));
    if (n.dead.length) {
      panel.append(h("h3", {}, icon("stranded"), " Stranded by"));
      const ul = h("ul");
      for (const d of n.dead) ul.append(h("li", {}, refButton(d.id), " – ", d.why));
      panel.append(ul, h("p", { class: "sub" }, "Reconcile it: replace or remove the need, put this item on the same branch, drop it, or add a decision that settles it."));
    }
    if (n.needs.length || n.when.length) {
      panel.append(h("h3", {}, "Needs"));
      const ul = h("ul");
      for (const id2 of n.needs) ul.append(h("li", {}, refButton(id2)));
      for (const w of n.when) ul.append(h("li", {}, refButton(w.decision), ` is ${w.is.join(" or ")}`));
      panel.append(ul);
    }
    if (n.dependents.length) {
      panel.append(h("h3", {}, "Unlocks"));
      const ul = h("ul");
      for (const id2 of n.dependents) ul.append(h("li", {}, refButton(id2)));
      panel.append(ul);
    }
    if (n.families.length) {
      panel.append(h("h3", {}, "Families"));
      for (const f of n.families) {
        const fam = DATA.families[f];
        panel.append(h("p", {}, h("button", { class: "ref", type: "button", title: "Show only this family", onclick: () => { $("#family").value = f; ui.family = f; refresh(); } }, fam.title), " – ", fam.summary));
      }
    }
    if (n.tags.length) panel.append(h("h3", {}, "Tags"), h("p", {}, n.tags.join(", ")));
    if (n.project || n.refs.length) {
      panel.append(h("h3", {}, "Links"));
      const ul = h("ul");
      if (n.project) ul.append(h("li", {}, "Project: ", h("a", { href: n.project.href }, n.project.label)));
      for (const r of n.refs) ul.append(h("li", {}, h("a", { href: r.href }, r.label)));
      panel.append(ul);
    }
    if (n.notes) panel.append(h("div", { class: "notes" }, h("h3", {}, "Notes"), html(n.notes)));
    openPanel();
    applyHighlight();
    reveal(id);
  }
  // Scroll the item into the part of the board the sticky headers and the drawer leave visible.
  function reveal(id) {
    if (!isGrid()) return;
    requestAnimationFrame(() => {
      const el = $(`#board .cell [data-id="${CSS.escape(id)}"]`);
      if (!el) return;
      const view = $("#boardView"), vr = view.getBoundingClientRect(), r = el.getBoundingClientRect();
      const corner = $("#board .corner");
      const left = vr.left + (corner ? corner.offsetWidth : 118) + 8, top = vr.top + (corner ? corner.offsetHeight : 120) + 8;
      const right = vr.right - (panelOpen() ? $("#panel").offsetWidth : 0) - 16, bottom = vr.bottom - 8;
      let dx = 0, dy = 0;
      if (r.left < left) dx = r.left - left - 24; else if (r.right > right) dx = r.right - right + 24;
      if (r.top < top) dy = r.top - top - 24; else if (r.bottom > bottom) dy = r.bottom - bottom + 24;
      if (dx || dy) view.scrollBy({ left: dx, top: dy });
    });
  }
  function showLane(key) {
    const lane = LANE_BY.get(key);
    const st = laneStats(lane);
    const panel = $("#panel");
    panel.replaceChildren();
    ui.selected = null;
    panel.append(h("button", { class: "close", type: "button", onclick: closePanel, "aria-label": "Close details" }, "Close"));
    panel.append(h("h2", {}, lane.title), h("p", {}, lane.summary), h("p", {}, countsText(st.counts)));
    if (lane.notes) panel.append(h("div", { class: "notes" }, h("h3", {}, "Notes"), html(lane.notes)));
    openPanel();
    applyHighlight();
  }
  function closePanel() {
    ui.selected = null;
    const panel = $("#panel");
    panel.classList.remove("open");
    panel.inert = true;
    document.body.style.setProperty("--drawer-offset", "0px");
    try { history.replaceState(null, "", location.pathname + location.search); } catch (e) {}
    applyHighlight();
  }

  // ------------------------------------------------------------------ chrome
  function renderStates() {
    const counts = {};
    for (const n of NODES) counts[n.state] = (counts[n.state] || 0) + 1;
    const list = $("#stateList");
    list.replaceChildren();
    let finished = false;
    for (const [key, st] of Object.entries(STATES)) {
      if (!counts[key]) continue;
      if (CLOSED.has(key) && !finished) { finished = true; list.append(h("div", { class: "mhead" }, "Finished")); }
      const box = h("input", { type: "checkbox", "data-state": key });
      box.checked = ui.states.has(key);
      list.append(h("div", { class: "srow", title: st.help },
        h("label", {}, box, icon(key), st.label, h("span", { class: "n" }, counts[key])),
        h("button", { class: "only", type: "button", "data-only": key, "aria-label": `Only ${st.label}` }, "only")));
    }
    const n = ui.states.size, total = Object.keys(counts).length;
    $("#stateSummary").textContent = isDefault() ? "all open" : n >= total ? "all" : n === 0 ? "none" : n === 1 ? STATES[[...ui.states][0]].label : `${n} of ${total}`;
  }
  function refresh() {
    renderStates();
    if (isGrid()) renderBoard(); else renderList();
    const live = NODES.filter(n => !CLOSED.has(n.state)).length;
    const now = NODES.filter(n => !CLOSED.has(n.state) && !n.steps).length;
    const hits = filtering() ? NODES.filter(hit).length : null;
    $("#sub").textContent = `${live} open (${now} can move now) · ${NODES.length - live} finished · ${LANES.length} lanes`
      + (hits == null ? "" : ` · ${plural(hits, "item")} match the filters`);
  }
  function setView(view) {
    ui.view = view;
    document.querySelectorAll(".seg button").forEach(x => x.setAttribute("aria-selected", String(x.dataset.view === view)));
    $("#boardView").hidden = !isGrid();
    $("#listView").hidden = isGrid();
    for (const id of ["#openAll", "#closeAll"]) $(id).hidden = !isGrid();
    $("#linkMode").parentElement.hidden = !isGrid();
    ui.hover = null;
    hideTip();
    refresh();
  }
  function resetFilters() {
    ui.q = ""; ui.family = ""; ui.tag = ""; ui.states = new Set(DEFAULT_STATES); ui.showClosed = false; ui.linkMode = DEFAULT_LINKS;
    $("#q").value = ""; $("#family").value = ""; $("#tag").value = ""; $("#linkMode").value = DEFAULT_LINKS;
    if (panelOpen()) closePanel();
    refresh();
  }
  function toggleLane(key) {
    if (ui.open.has(key)) ui.open.delete(key); else ui.open.add(key);
    saveOpen();
    refresh();
    requestAnimationFrame(() => {
      const head = $(`#board .lhead[data-lane="${CSS.escape(key)}"]`);
      if (head && ui.open.has(key)) {
        const view = $("#boardView").getBoundingClientRect(), r = head.getBoundingClientRect();
        if (r.left < view.left + 118 || r.right > view.right) head.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    });
  }

  function init() {
    for (const [k, f] of Object.entries(DATA.families)) $("#family").append(h("option", { value: k }, f.title));
    for (const [k, d] of Object.entries(DATA.tags)) $("#tag").append(h("option", { value: k, title: d }, k));
    $("#q").addEventListener("input", e => { ui.q = e.target.value.trim().toLowerCase(); refresh(); });
    $("#family").addEventListener("change", e => { ui.family = e.target.value; refresh(); });
    $("#tag").addEventListener("change", e => { ui.tag = e.target.value; refresh(); });
    const menus = [["#stateBtn", "#stateMenu"], ["#themeBtn", "#themeMenu"]];
    const closeMenus = except => { for (const [b, m] of menus) if (m !== except) { $(m).hidden = true; $(b).setAttribute("aria-expanded", "false"); } };
    for (const [b, m] of menus) $(b).addEventListener("click", () => {
      const open = $(m).hidden;
      closeMenus(m);
      $(m).hidden = !open; $(b).setAttribute("aria-expanded", String(open));
    });
    // the path is taken when the click starts, so a menu row its own handler re-rendered still counts as inside
    document.addEventListener("click", e => { if (!e.composedPath().some(el => el.classList && el.classList.contains("pop"))) closeMenus(null); });
    document.addEventListener("keydown", e => { if (e.key === "Escape" && menus.some(([, m]) => !$(m).hidden)) { e.stopImmediatePropagation(); closeMenus(null); } }, true);
    $("#stateList").addEventListener("change", e => {
      const key = e.target.dataset.state;
      if (!key) return;
      if (e.target.checked) ui.states.add(key); else ui.states.delete(key);
      refresh();
      const again = $(`#stateList [data-state="${CSS.escape(key)}"]`);
      if (again) again.focus();
    });
    $("#stateList").addEventListener("click", e => {
      const only = e.target.closest("[data-only]");
      if (only) { ui.states = new Set([only.dataset.only]); refresh(); }
    });
    $("#stateAll").addEventListener("click", () => { ui.states = new Set(STATE_ORDER); refresh(); });
    $("#resetAll").addEventListener("click", resetFilters);
    $("#stateReset").addEventListener("click", () => { ui.states = new Set(DEFAULT_STATES); refresh(); });
    $("#linkMode").value = ui.linkMode;
    $("#linkMode").addEventListener("change", e => { ui.linkMode = e.target.value; applyHighlight(); });
    $("#openAll").addEventListener("click", () => { ui.open = new Set(LANES.map(l => l.key)); saveOpen(); refresh(); });
    $("#closeAll").addEventListener("click", () => { ui.open = new Set(); saveOpen(); refresh(); });
    document.querySelectorAll(".seg button").forEach(b => b.addEventListener("click", () => setView(b.dataset.view)));
    const THEME_ICON = { system: "◐", light: "☀", dark: "☾" };
    const showTheme = () => {
      const t = document.documentElement.dataset.theme || "system";
      $("#themeBtn").textContent = THEME_ICON[t];
      $("#themeBtn").setAttribute("aria-label", `Theme: ${t}`);
      $("#themeBtn").title = `Theme: ${t}`;
      document.querySelectorAll("[data-theme-choice]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.themeChoice === t)));
    };
    $("#themeMenu").addEventListener("click", e => {
      const b = e.target.closest("[data-theme-choice]");
      if (!b) return;
      const t = b.dataset.themeChoice;
      if (t === "system") { delete document.documentElement.dataset.theme; try { localStorage.removeItem("roadmap-graph-theme"); } catch (err) {} }
      else { document.documentElement.dataset.theme = t; try { localStorage.setItem("roadmap-graph-theme", t); } catch (err) {} }
      closeMenus(null);
      showTheme();
      applyHighlight();
    });
    showTheme();

    const board = $("#board");
    // a click on an item selects it, on the selected item again or on empty space unselects it
    $("#boardView").addEventListener("click", e => {
      const item = e.target.closest("[data-id], [data-goto]");
      if (item) { toggleSelect(item.dataset.id || item.dataset.goto); return; }
      const notes = e.target.closest("[data-lane-notes]");
      if (notes) { showLane(notes.dataset.laneNotes); return; }
      if (e.target.closest("[data-show-closed]")) { ui.showClosed = true; refresh(); return; }
      const toggle = e.target.closest("[data-toggle]");
      if (toggle) { toggleLane(toggle.dataset.toggle); return; }
      const head = e.target.closest(".lhead");
      if (head) { if (!head.classList.contains("m-open")) toggleLane(head.dataset.lane); return; }
      if (e.target.closest("button, a, input, select")) return;
      if (panelOpen()) closePanel();
    });
    $("#listView").addEventListener("click", e => {
      const row = e.target.closest("tr.item");
      if (row) { toggleSelect(row.dataset.id); return; }
      if (e.target.closest("button, a, input, select, th")) return;
      if (panelOpen()) closePanel();
    });
    $("#listView").addEventListener("keydown", e => {
      const row = e.key === "Enter" && e.target.closest("tr.item");
      if (row) toggleSelect(row.dataset.id);
    });
    const enter = e => {
      const item = e.target.closest(".cell [data-id], [data-goto]");
      if (!item) return;
      const id = item.dataset.id || item.dataset.goto;
      showTip(item);
      if (ui.hover !== id) { ui.hover = id; applyHighlight(); }
    };
    const leave = e => {
      const item = e.target.closest(".cell [data-id], [data-goto]");
      if (!item || (e.relatedTarget && item.contains(e.relatedTarget))) return;
      hideTip();
      const next = e.relatedTarget && e.relatedTarget.closest && e.relatedTarget.closest(".cell [data-id], [data-goto]");
      if (!next && ui.hover) { ui.hover = null; applyHighlight(); }
    };
    board.addEventListener("pointerover", enter);
    board.addEventListener("pointerout", leave);
    board.addEventListener("focusin", enter);
    board.addEventListener("focusout", leave);
    $("#boardView").addEventListener("scroll", hideTip, { passive: true });
    let pending = 0;
    new ResizeObserver(() => {
      cancelAnimationFrame(pending);
      pending = requestAnimationFrame(() => {
        if (panelOpen()) document.body.style.setProperty("--drawer-offset", $("#panel").offsetWidth + "px");
        applyHighlight();
      });
    }).observe($("#boardView"));
    document.addEventListener("keydown", e => {
      if (e.key === "Escape") { hideTip(); if (panelOpen()) closePanel(); }
      if (e.key === "/" && document.activeElement && !/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName)) { e.preventDefault(); $("#q").focus(); }
    });
    setView(ui.view);
    const hash = decodeURIComponent(location.hash.slice(1));
    if (hash && BY.has(hash)) select(hash);
  }
  init();
})();
</script>
</body>
</html>
"""
