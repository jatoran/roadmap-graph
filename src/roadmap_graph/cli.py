"""The `roadmap` command: read a roadmap at any granularity, edit it safely, verify and render it, and work with
the catalog of every registered roadmap.

The roadmap a command acts on is `--at <name or folder>`, else `ROADMAP_DIR`, else the nearest roadmap folder
at or above the working directory (a folder with registry.json and nodes/, or such a folder named `roadmap`
inside it). Catalog commands (`init`, `register`, `unregister`, `catalog`, `portfolio`, `check --all`, `guide`)
need no roadmap.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import date
from importlib import resources
from pathlib import Path

from . import __version__, activity, clock, graph, links, portfolio, recurrence, render, scaffold, views
from . import check as checker
from .catalog import Catalog, CatalogError
from .edit import EditError, Session, parse_assignments, parse_options, parse_when
from .html_view import STATE_STYLE
from .model import (ID_RE, KINDS, PRIORITIES, STATUSLESS, dump, is_roadmap_dir, load, natural_key, save_node)

EXIT_OK, EXIT_INVALID, EXIT_USAGE = 0, 1, 2
OUTCOMES = {EXIT_OK: "ok", EXIT_INVALID: "invalid", EXIT_USAGE: "usage"}
CATALOG_COMMANDS = {"init", "register", "unregister", "catalog", "portfolio", "guide", "states"}


class LocateError(Exception):
    """No roadmap for a command that needs one."""


def _split(values: list[str] | None) -> list[str]:
    out = []
    for value in values or []:
        out += [v.strip() for v in value.split(",") if v.strip()]
    return out


def _node_json(ctx: views.Context, node_id: str) -> dict:
    info = ctx.info[node_id]
    rank = ctx.rank.get(node_id)
    return {**ctx.node(node_id), "state": info.state, "unmet": info.unmet, "pending": info.pending,
            "stranded_by": {n: ctx.why_dead(n) for n in info.dead},
            "unlocks": ctx.reverse.get(node_id, []), "has_notes": ctx.has_notes(node_id),
            "effective_priority": rank.priority if rank else None, "priority_from": rank.via if rank else None,
            "unblocks": rank.unblocks if rank else 0,
            "finished_on": graph.finished_on(ctx.roadmap.nodes, ctx.info, node_id),
            "window_opens": _opens(ctx.node(node_id))}


def _opens(node: dict) -> str | None:
    """For a recurring item, the day its next occurrence opens."""
    if node.get("kind") != "recurring":
        return None
    opens = recurrence.window_opens(node)
    return opens.isoformat() if opens else None


def _print(text: str) -> None:
    sys.stdout.write(text.rstrip("\n") + "\n")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="roadmap", description="Roadmaps as dependency graphs. Start with `roadmap` "
                                "(the overview) inside a roadmap, or `roadmap catalog`; `roadmap guide` explains everything.")
    p.add_argument("--at", help="the roadmap: a catalog name or a folder (default: the nearest roadmap at or above here)")
    p.add_argument("--json", action="store_true", help="machine-readable output for read commands")
    p.add_argument("--today", help="evaluate states, and date edits, as of this date (YYYY-MM-DD) instead of today "
                                   "in the roadmap's time zone")
    p.add_argument("--version", action="version", version=f"roadmap-graph {__version__}")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("overview", help="one screen: lanes, counts, what can start, recurring items due, open decisions, open asks")
    ls = sub.add_parser("list", help="one line per node, filtered")
    for flag in ("lane", "family", "tag", "kind", "owner", "who"):
        ls.add_argument(f"--{flag}")
    ls.add_argument("--state", action="append", help="one or more states, comma-separated")
    ls.add_argument("--all", action="store_true", help="include done, decided, not-taken and dropped")
    ln = sub.add_parser("lane", help="one lane with its notes pointer")
    ln.add_argument("key")
    ln.add_argument("--all", action="store_true")
    fm = sub.add_parser("family", help="one family with its notes")
    fm.add_argument("key")
    fm.add_argument("--all", action="store_true")
    sh = sub.add_parser("show", help="full record of one or more nodes, with notes")
    sh.add_argument("ids", nargs="+")
    sh.add_argument("--no-notes", action="store_true")
    rd = sub.add_parser("ready", help="work in progress, recurring items due now, then what can start now, ranked by "
                                      "priority and by how much each unblocks")
    rd.add_argument("--lane")
    sub.add_parser("decisions", help="open decisions with options and what each turns on, cuts and strands").add_argument("--all", action="store_true")
    sub.add_parser("dead", help="dead routes: stranded nodes to reconcile, branches decisions closed, dropped nodes, and what open decisions would strand")
    wt = sub.add_parser("waiting", help="open asks by who must act, with what each unblocks")
    wt.add_argument("--who")
    pa = sub.add_parser("path", help="everything that must happen before a node")
    pa.add_argument("id")
    im = sub.add_parser("impact", help="everything open that waits on a node")
    im.add_argument("id")
    se = sub.add_parser("search", help="find nodes by text in their fields and notes")
    se.add_argument("text")
    sub.add_parser("states", help="what each computed state means")

    ad = sub.add_parser("add", help="add a node (validated before anything is written)")
    ad.add_argument("id", nargs="?", help="explicit id; or use --prefix for the next free number")
    ad.add_argument("--prefix")
    ad.add_argument("--kind", choices=KINDS)
    ad.add_argument("--lane", required=True)
    ad.add_argument("--title", required=True)
    ad.add_argument("--summary", required=True)
    for flag in ("next", "done-when", "owner", "who", "project", "commitment", "question", "not-before", "due",
                 "recommendation", "decided-by"):
        ad.add_argument(f"--{flag}")
    ad.add_argument("--every", help="recurring: the cadence, such as 1w, 2w, 1m, 3m, 1y or 10d; --due is the first occurrence")
    ad.add_argument("--lead", help="recurring: how early each occurrence opens, such as 3d or 1w "
                                   "(default: half a period, at most a week)")
    ad.add_argument("--priority", choices=PRIORITIES, help="default P2; P1 also raises everything it needs")
    ad.add_argument("--created-on", help="backdate the node's creation (YYYY-MM-DD); default: today")
    ad.add_argument("--status", help="default: planned (work, ask) or open (decision); none for a milestone or recurring item")
    for flag in ("needs", "family", "tag", "ref", "blocks"):
        ad.add_argument(f"--{flag}", action="append", help="repeatable or comma-separated")
    ad.add_argument("--when", action="append", help="DECISION=option[,option]: on that branch only")
    ad.add_argument("--option", action="append", help="decision option key=Label (repeatable)")

    st = sub.add_parser("set", help="set or clear scalar fields: field=value (empty value clears); dates too, "
                                    "such as created_on=, updated_on=, done.on= to backdate")
    st.add_argument("id")
    st.add_argument("assignments", nargs="+")
    for name in ("needs", "tags", "families", "refs"):
        cmd = sub.add_parser(name, help=f"edit a node's {name} list: +X -Y (the command is the field name)")
        cmd.add_argument("id")
        cmd.add_argument("changes", nargs="+")
    wh = sub.add_parser("when", help="branch conditions: +DECISION=opt[,opt] -DECISION, or --clear")
    wh.add_argument("id")
    wh.add_argument("changes", nargs="*")
    wh.add_argument("--clear", action="store_true")
    sa = sub.add_parser("start", help="planned work becomes active; an ask is marked sent")
    sa.add_argument("id")
    sa.add_argument("--on")
    dn = sub.add_parser("done", help="mark work or an ask done, or complete a recurring item's open occurrence "
                                     "(its due date moves to the next), with evidence")
    dn.add_argument("id")
    dn.add_argument("--evidence", required=True)
    dn.add_argument("--on")
    dn.add_argument("--early", action="store_true", help="recurring: complete an occurrence before its window opens")
    dr = sub.add_parser("drop", help="mark a node dropped, with a reason (nodes are never deleted)")
    dr.add_argument("id")
    dr.add_argument("--reason", required=True)
    dr.add_argument("--replaced-by", help="the node that supersedes it: live nodes that need it then need this one")
    dr.add_argument("--on")
    sub.add_parser("reopen", help="back to planned (or open), clearing done, dropped or decided records; "
                                  "a recurring item: undo its last occurrence").add_argument("id")
    de = sub.add_parser("decide", help="record a decision: an option key (with --answer for the decider's words), "
                                       "--other --answer when the answer is none of the options, or --answer alone "
                                       "for a decision without options")
    de.add_argument("id")
    de.add_argument("option", nargs="?")
    de.add_argument("--answer")
    de.add_argument("--other", action="store_true",
                    help="none of the options: --answer says what was decided instead (closes every option's branch)")
    de.add_argument("--by")
    de.add_argument("--on")
    op = sub.add_parser("option", help="decision options: +key=Label -key")
    op.add_argument("id")
    op.add_argument("changes", nargs="+")
    rn = sub.add_parser("rename", help="change an id everywhere in the roadmap")
    rn.add_argument("old")
    rn.add_argument("new")
    nt = sub.add_parser("note", help="append a dated line to a node's, family's or lane's notes")
    nt.add_argument("target", help="node id, family:<key>, lane:<key> or roadmap")
    nt.add_argument("text")
    nt.add_argument("--on")
    df = sub.add_parser("define", help="add a lane, family, tag, party or prefix to the registry")
    df.add_argument("section", choices=("lane", "family", "tag", "party", "prefix"))
    df.add_argument("key")
    df.add_argument("--title", help="lane or family title; for a prefix, its kinds, comma-separated")
    df.add_argument("--summary", required=True, help="one line: what it is")
    df.add_argument("--after", help="lane only: place it after this lane")
    cf = sub.add_parser("configure", help="set the roadmap's settings: title=, timezone= (IANA), refs_root= (empty clears)")
    cf.add_argument("assignments", nargs="+")

    ck = sub.add_parser("check", help="verify the roadmap (or with --all every active registered one); exit 1 on any error")
    ck.add_argument("--strict", action="store_true", help="warnings fail too")
    ck.add_argument("--all", action="store_true", help="every active roadmap in the catalog")
    sub.add_parser("render", help="regenerate views/INDEX.md and views/roadmap.html")
    sub.add_parser("fmt", help="rewrite every node file in canonical form")

    it = sub.add_parser("init", help="create a new roadmap folder and register it in the catalog")
    it.add_argument("folder", help="a new or empty folder, usually <project>/roadmap")
    it.add_argument("--name", help="its catalog name, kebab-case (required unless --no-register)")
    it.add_argument("--title", required=True)
    it.add_argument("--owner", help="who owns it: the project, person or team (catalog and the owner party)")
    it.add_argument("--purpose", help="one line for the catalog: what the roadmap plans")
    it.add_argument("--timezone", help="IANA zone its dates follow, such as Europe/London (default: this machine's)")
    it.add_argument("--refs-root", help="the folder project and refs paths are relative to, from the roadmap folder (default ..)")
    it.add_argument("--lane", nargs=3, action="append", metavar=("KEY", "TITLE", "SUMMARY"),
                    help="a lane (repeatable); default one lane, main")
    it.add_argument("--no-register", action="store_true", help="do not add it to the catalog")
    rg = sub.add_parser("register", help="add an existing roadmap folder to the catalog, or change an entry with --update")
    rg.add_argument("folder", nargs="?", help="the roadmap folder (default: the --at or nearest roadmap)")
    rg.add_argument("--name", required=True)
    rg.add_argument("--title", help="default: the roadmap's own title")
    rg.add_argument("--owner")
    rg.add_argument("--purpose")
    rg.add_argument("--status", choices=("active", "archived"), help="archived roadmaps leave portfolio and check --all")
    rg.add_argument("--update", action="store_true", help="change an existing entry")
    ur = sub.add_parser("unregister", help="remove a roadmap from the catalog (its folder is untouched)")
    ur.add_argument("name")
    sub.add_parser("catalog", help="every registered roadmap, with live counts")
    sub.add_parser("portfolio", help="what is in progress, due and next in every active roadmap")
    sub.add_parser("guide", help="print the full guide: concepts, every command and every rule")
    return p


def _changes(items: list[str]) -> tuple[list[str], list[str]]:
    add, remove = [], []
    for item in items:
        if item.startswith("+"):
            add += _split([item[1:]])
        elif item.startswith("-"):
            remove += _split([item[1:]])
        else:
            add += _split([item])
    return add, remove


# Commands whose changes may start with "-" (a removal), which argparse would otherwise read as options.
_CHANGE_COMMANDS = {"needs", "tags", "families", "refs", "when", "option"}
_CHANGE_FLAGS = {"--clear", "-h", "--help"}
_VALUE_OPTIONS = {"--today", "--at"}


def _protect_removals(argv: list[str]) -> list[str]:
    """Insert `--` after a change command's id, so `-X` removals reach it as positional changes."""
    i = 0
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] in _VALUE_OPTIONS else 1
    if i >= len(argv) or argv[i] not in _CHANGE_COMMANDS or "--" in argv:
        return argv
    head, rest = argv[: i + 2], argv[i + 2:]
    flags = [t for t in rest if t in _CHANGE_FLAGS]
    return head + flags + ["--"] + [t for t in rest if t not in _CHANGE_FLAGS]


def locate(at: str | None, catalog: Catalog | None, cwd: Path | None = None) -> Path:
    """The roadmap folder a command acts on (see the module docstring)."""
    def folder(path: Path) -> Path | None:
        for candidate in (path, path / "roadmap"):
            if is_roadmap_dir(candidate):
                return candidate.resolve()
        return None

    if at:
        if catalog is not None and catalog.get(at):
            path = catalog.path_of(at)
            if path is None or not is_roadmap_dir(path):
                raise LocateError(f"{at} is registered at {path}, which is not a roadmap folder; "
                                  f"`roadmap register <folder> --name {at} --update` points it at the right one")
            return path.resolve()
        found = folder(Path(at))
        if found:
            return found
        raise LocateError(f"{at} is neither a registered roadmap nor a roadmap folder; `roadmap catalog` lists the registered ones")
    env = os.environ.get("ROADMAP_DIR")
    if env:
        found = folder(Path(env))
        if found:
            return found
        raise LocateError(f"ROADMAP_DIR={env} is not a roadmap folder")
    cwd = (cwd or Path.cwd()).resolve()
    for path in (cwd, *cwd.parents):
        found = folder(path)
        if found:
            return found
    raise LocateError("no roadmap here: run inside a roadmap folder or its project, or pass --at <name or folder>. "
                      "`roadmap catalog` lists registered roadmaps; `roadmap init <folder> --name <name> --title \"...\"` starts one; "
                      "`roadmap guide` explains the framework")


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    raw = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(_protect_removals(raw))
    started = time.perf_counter()
    cmd = args.cmd or "overview"
    entry: dict = {"event": "command", "run": uuid.uuid4().hex[:12], "command": cmd, "argv": raw}
    log_base: Path | None = None
    code = None
    try:
        try:
            catalog = Catalog.load()
        except CatalogError as exc:
            catalog = None
            print(f"WARNING catalog not read: {exc}", file=sys.stderr)
            entry["catalog_problem"] = str(exc)
        fixed = date.fromisoformat(args.today) if args.today else None
        if cmd in CATALOG_COMMANDS or (cmd == "check" and args.all):
            if catalog is not None:
                log_base = catalog.log_base
            code = _catalog_command(cmd, args, catalog, fixed, entry)
            return code
        base = locate(args.at, catalog)
        roadmap = load(base)
        try:
            today = fixed or clock.today(roadmap.timezone)
        except clock.UnknownZone as exc:
            today = clock.today(None)
            print(f"WARNING {exc}; using this machine's date, {today.isoformat()}", file=sys.stderr)
        links.attach(roadmap, today, catalog)
        log_base = roadmap.base
        entry.update(roadmap=roadmap.name or base.as_posix(), today=today.isoformat())
        code = _run(cmd, args, roadmap, today, entry)
        return code
    except LocateError as exc:
        print(str(exc), file=sys.stderr)
        code = EXIT_USAGE
        entry.update(level="warning", error=str(exc))
        return code
    except BrokenPipeError:
        # The reader closed the pipe (`roadmap ... | head`): stop writing quietly.
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        code = EXIT_OK
        entry["outcome"] = "output-closed"
        return code
    except BaseException as exc:
        entry.update(level="error", outcome="crashed", error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        entry.setdefault("outcome", OUTCOMES.get(code, str(code)))
        entry["exit"] = code
        entry["duration_ms"] = round((time.perf_counter() - started) * 1000)
        if log_base is not None:
            activity.record(log_base, entry)


def _run(cmd: str, args, roadmap, today: date, entry: dict) -> int:
    if cmd in ("check", "render", "fmt"):
        return _maintenance(cmd, args, roadmap, today, entry)
    if cmd in READERS:
        if roadmap.problems:
            for problem in roadmap.problems:
                print(f"ERROR   {problem.path}: {problem.message}", file=sys.stderr)
        return READERS[cmd](args, views.Context(roadmap, today))
    try:
        session = Session(roadmap, today)
        message = _edit(cmd, args, session, today)
        result = session.commit()
    except EditError as exc:
        print(str(exc), file=sys.stderr)
        entry.update(level="warning", outcome="refused", error=str(exc)[:4000])
        return EXIT_INVALID
    _print(message)
    if result.written:
        _print("wrote: " + ", ".join(result.written))
    for note in result.messages:
        print(note, file=sys.stderr)
    entry.update(result=message, written=result.written, messages=len(result.messages))
    return EXIT_OK


def _maintenance(cmd, args, roadmap, today, entry: dict) -> int:
    if cmd == "fmt":
        if roadmap.problems:
            for problem in roadmap.problems:
                print(f"ERROR   {problem.path}: {problem.message}", file=sys.stderr)
            return EXIT_INVALID
        changed = [i for i in sorted(roadmap.nodes, key=natural_key) if roadmap.raw[i] != dump(roadmap.nodes[i])]
        for node_id in changed:
            save_node(roadmap, roadmap.nodes[node_id])
        written = render.write_views(roadmap, today) if not [i for i in checker.check(roadmap, today, views=False) if i.level == "error"] else []
        _print(f"formatted {len(changed)} node file(s)" + (": " + ", ".join(changed) if changed else "") + (f"; wrote {', '.join(written)}" if written else ""))
        entry["written"] = [f"nodes/{i}.json" for i in changed] + written
        return EXIT_OK
    if cmd == "render":
        errors = [i for i in checker.check(roadmap, today, views=False) if i.level == "error"]
        if errors:
            _print("\n".join(i.line() for i in errors))
            _print("not rendered: fix the errors first")
            entry["errors"] = len(errors)
            return EXIT_INVALID
        written = render.write_views(roadmap, today)
        _print("views up to date" if not written else "wrote " + ", ".join(written))
        entry["written"] = written
        return EXIT_OK
    issues = checker.check(roadmap, today)
    errors = [i for i in issues if i.level == "error"]
    warnings = [i for i in issues if i.level == "warning"]
    for issue in errors + warnings:
        _print(issue.line())
    _print(f"check: {len(roadmap.nodes)} nodes, {len(errors)} error(s), {len(warnings)} warning(s)")
    entry.update(errors=len(errors), warnings=len(warnings))
    if errors or (args.strict and warnings):
        return EXIT_INVALID
    return EXIT_OK


def _edit(cmd, args, session: Session, today: date) -> str:
    on = getattr(args, "on", None) or today.isoformat()
    if cmd == "add":
        if bool(args.id) == bool(args.prefix):
            raise EditError("give an id, or --prefix for the next free number")
        node_id = args.id or session.rm.next_id(args.prefix)
        match = ID_RE.match(node_id)
        kinds = session.registry.get("prefixes", {}).get(match.group(1) if match else "", {}).get("kinds", [])
        kind = args.kind or (kinds[0] if len(kinds) == 1 else None)
        if not kind:
            raise EditError(f"--kind is required for prefix {match.group(1) if match else node_id} ({', '.join(kinds) or 'unknown prefix'})")
        node = {
            "id": node_id, "kind": kind, "title": args.title, "lane": args.lane, "summary": args.summary,
            "status": args.status or (None if kind in STATUSLESS else ("open" if kind == "decision" else "planned")),
            "commitment": None if args.commitment == "committed" else args.commitment,
            "priority": args.priority, "owner": args.owner, "who": args.who, "question": args.question,
            "next": args.next, "done_when": args.done_when, "not_before": args.not_before, "due": args.due,
            "every": args.every, "lead": args.lead,
            "project": args.project, "recommendation": args.recommendation, "decided_by": args.decided_by,
            "created_on": args.created_on,
            "needs": _split(args.needs), "families": _split(args.family), "tags": _split(args.tag),
            "refs": _split(args.ref),
        }
        when = parse_when(args.when or [])
        if when:
            node["when"] = [{"decision": d, "is": o} for d, o in when.items()]
        options = parse_options(args.option or [])
        if options:
            node["options"] = [{"key": k, "label": v} for k, v in options.items()]
        session.add(node, _split(args.blocks))
        blocked = _split(args.blocks)
        return f"added {node_id}" + (f"; {', '.join(blocked)} now need{'s' if len(blocked) == 1 else ''} it" if blocked else "")
    if cmd == "set":
        session.set_fields(args.id, parse_assignments(args.assignments))
        return f"updated {args.id}"
    if cmd in ("needs", "tags", "families", "refs"):
        add, remove = _changes(args.changes)
        session.adjust_list(args.id, cmd, add, remove)
        return f"updated {args.id} {cmd}"
    if cmd == "when":
        add = parse_when([c[1:] if c.startswith("+") else c for c in args.changes if not c.startswith("-")])
        remove = [c[1:] for c in args.changes if c.startswith("-")]
        session.set_when(args.id, add, remove, args.clear)
        return f"updated {args.id} branch conditions"
    if cmd == "start":
        session.start(args.id, on)
        return f"{args.id} is active"
    if cmd == "done":
        return session.done(args.id, args.evidence, on, args.early)
    if cmd == "drop":
        rewired = session.drop(args.id, args.reason, on, args.replaced_by)
        return f"{args.id} is dropped" + (f"; {', '.join(rewired)} now need{'s' if len(rewired) == 1 else ''} {args.replaced_by}"
                                          if rewired else "")
    if cmd == "reopen":
        return session.reopen(args.id)
    if cmd == "decide":
        session.decide(args.id, args.option, args.answer, args.by, on, other=args.other)
        return f"{args.id} decided" + (" as none of its options" if args.other else "")
    if cmd == "option":
        add, remove = {}, []
        for change in args.changes:
            if change.startswith("-"):
                remove.append(change[1:])
            else:
                add.update(parse_options([change.lstrip("+")]))
        session.options(args.id, add, remove)
        return f"updated {args.id} options"
    if cmd == "rename":
        touched = session.rename(args.old, args.new)
        return (f"renamed {args.old} to {args.new}" + (f"; updated {', '.join(touched)}" if touched else "")
                + f". Documents outside the roadmap folder, and other roadmaps' needs on it, still say {args.old}: "
                  f"search for it and update them.")
    if cmd == "note":
        rm = session.rm
        target = args.target
        if target == "roadmap":
            session.note(rm.global_notes_path(), "Roadmap notes", args.text, on)
        elif target.startswith("family:"):
            key = target.split(":", 1)[1]
            if key not in session.registry.get("families", {}):
                raise EditError(f"no family {key}")
            session.note(rm.family_notes_path(key), f"Family {key}: {session.registry['families'][key]['title']}", args.text, on)
        elif target.startswith("lane:"):
            key = target.split(":", 1)[1]
            if key not in [l["key"] for l in session.registry.get("lanes", [])]:
                raise EditError(f"no lane {key}")
            session.note(rm.lane_notes_path(key), f"Lane {key}", args.text, on)
        else:
            node = session.touch(target)  # a note is part of the node's record, so it updates the node
            session.note(rm.notes_path(target), f"{target}: {node.get('title')}", args.text, on)
        return f"noted on {target}"
    if cmd == "define":
        session.define(args.section, args.key, args.title, args.summary, args.after)
        return f"defined {args.section} {args.key}"
    if cmd == "configure":
        session.configure(parse_assignments(args.assignments))
        return "updated the settings: " + ", ".join(parse_assignments(args.assignments))
    raise EditError(f"unknown command {cmd}")


# --------------------------------------------------------------------------- catalog commands

def _catalog_command(cmd: str, args, catalog: Catalog | None, today: date | None, entry: dict) -> int:
    if cmd == "guide":
        _print(resources.files("roadmap_graph").joinpath("guide.md").read_text(encoding="utf-8"))
        return EXIT_OK
    if cmd == "states":
        if args.json:
            _print(json.dumps({k: {"label": STATE_STYLE[k][0], "icon": STATE_STYLE[k][1], "help": v}
                               for k, v in graph.STATE_HELP.items()}, indent=1, ensure_ascii=False))
        else:
            _print("\n".join(f"{k:<17} {v}" for k, v in graph.STATE_HELP.items()))
        return EXIT_OK
    if catalog is None:
        print("the catalog cannot be read (see the warning above); fix or move it aside, then retry", file=sys.stderr)
        return EXIT_INVALID
    day = today or clock.today(None)
    try:
        if cmd == "init":
            return _init(args, catalog, day, entry)
        if cmd == "register":
            folder = Path(args.folder) if args.folder else locate(args.at, catalog)
            roadmap = load(folder)
            title = args.title if args.title is not None else (roadmap.title if not args.update else None)
            record = catalog.register(args.name, folder, day, title=title, owner=args.owner, purpose=args.purpose,
                                      update=args.update)
            if args.status:
                catalog.set_status(args.name, args.status)
            catalog.save()
            entry.update(roadmap=args.name, written=[catalog.path.as_posix()])
            _print(f"{'updated' if args.update else 'registered'} {args.name}: {record['path']}")
            return EXIT_OK
        if cmd == "unregister":
            record = catalog.unregister(args.name)
            catalog.save()
            entry.update(roadmap=args.name, written=[catalog.path.as_posix()])
            _print(f"unregistered {args.name}; its folder is untouched: {record.get('path')}")
            return EXIT_OK
    except CatalogError as exc:
        print(str(exc), file=sys.stderr)
        entry.update(level="warning", outcome="refused", error=str(exc))
        return EXIT_INVALID
    if cmd == "catalog":
        rows = portfolio.catalog_data(catalog, today)
        _print(json.dumps(rows, indent=1, ensure_ascii=False) if args.json else portfolio.catalog_text(catalog, rows))
        return EXIT_OK
    if cmd == "portfolio":
        rows = portfolio.portfolio_data(catalog, today)
        _print(json.dumps(rows, indent=1, ensure_ascii=False) if args.json else portfolio.portfolio_text(rows))
        return EXIT_OK
    if cmd == "check":
        lines, ok = portfolio.check_all(catalog, today, args.strict)
        _print("\n".join(lines))
        entry["roadmaps"] = len(catalog.active())
        return EXIT_OK if ok else EXIT_INVALID
    raise LocateError(f"unknown command {cmd}")


def _init(args, catalog: Catalog, today: date, entry: dict) -> int:
    if not args.no_register and not args.name:
        print("--name is required to register the new roadmap (or pass --no-register)", file=sys.stderr)
        return EXIT_USAGE
    if args.timezone and not clock.known(args.timezone):
        print(f"unknown time zone {args.timezone!r}: use an IANA name such as Europe/London", file=sys.stderr)
        return EXIT_USAGE
    if not args.no_register:
        # Fail before writing anything when the name is taken.
        if catalog.get(args.name):
            print(f"{args.name} is already registered ({catalog.get(args.name).get('path')})", file=sys.stderr)
            return EXIT_INVALID
    lanes = [tuple(lane) for lane in args.lane] if args.lane else None
    try:
        written = scaffold.init(Path(args.folder), args.title, today, timezone=args.timezone, refs_root=args.refs_root,
                                owner=args.owner, lanes=lanes)
    except scaffold.ScaffoldError as exc:
        print(str(exc), file=sys.stderr)
        entry.update(level="warning", outcome="refused", error=str(exc))
        return EXIT_INVALID
    folder = Path(args.folder).resolve()
    _print(f"created {folder.as_posix()}: " + ", ".join(written))
    entry.update(written=[(folder / w).as_posix() for w in written])
    if not args.no_register:
        catalog.register(args.name, folder, today, title=args.title, owner=args.owner, purpose=args.purpose)
        catalog.save()
        entry["roadmap"] = args.name
        _print(f"registered {args.name} in {catalog.path.as_posix()}")
    _print("Next: `roadmap define lane ...` for parallel lanes, `roadmap add --prefix W --lane main --title ... --summary ...` "
           "for work; `roadmap guide` explains the rest.")
    return EXIT_OK


# --------------------------------------------------------------------------- readers

def _overview(args, ctx):
    if args.json:
        states = {}
        for i in ctx.roadmap.nodes:
            states.setdefault(ctx.state(i), []).append(i)
        _print(json.dumps({"title": ctx.roadmap.title, "name": ctx.roadmap.name, "today": ctx.today.isoformat(),
                           "timezone": ctx.roadmap.timezone, "lanes": ctx.roadmap.lanes,
                           "by_state": {k: sorted(v, key=natural_key) for k, v in states.items()},
                           "settled_recently": {"days": views.SETTLED_DAYS, "nodes": views.settled_recently(ctx)}}, indent=1))
    else:
        _print(views.overview(ctx))
    return EXIT_OK


def _list(args, ctx):
    states = set(_split(args.state)) if args.state else None
    if states and not states <= set(graph.STATES):
        print(f"unknown state(s): {', '.join(sorted(states - set(graph.STATES)))}; run `roadmap states`", file=sys.stderr)
        return EXIT_USAGE
    ids = views.select(ctx, lane=args.lane, family=args.family, tag=args.tag, states=states, kind=args.kind,
                       owner=args.owner, who=args.who, include_all=args.all)
    _print(json.dumps([_node_json(ctx, i) for i in ids], indent=1, ensure_ascii=False) if args.json else views.listing(ctx, ids))
    return EXIT_OK


def _lane(args, ctx):
    if args.key not in ctx.roadmap.lane_keys:
        print(f"no lane {args.key}; lanes: {', '.join(ctx.roadmap.lane_keys)}", file=sys.stderr)
        return EXIT_USAGE
    _print(views.lane_view(ctx, args.key, args.all))
    return EXIT_OK


def _family(args, ctx):
    if args.key not in ctx.roadmap.families:
        print(f"no family {args.key}; families: {', '.join(sorted(ctx.roadmap.families))}", file=sys.stderr)
        return EXIT_USAGE
    _print(views.family_view(ctx, args.key, args.all))
    return EXIT_OK


def _show(args, ctx):
    missing = [i for i in args.ids if i not in ctx.roadmap.nodes]
    if missing:
        print(f"unknown: {', '.join(missing)}", file=sys.stderr)
        return EXIT_USAGE
    if args.json:
        _print(json.dumps([_node_json(ctx, i) for i in args.ids], indent=1, ensure_ascii=False))
    else:
        _print("\n\n".join(views.show(ctx, i, notes=not args.no_notes) for i in args.ids))
    return EXIT_OK


def _ready(args, ctx):
    if args.lane and args.lane not in ctx.roadmap.lane_keys:
        print(f"no lane {args.lane}; lanes: {', '.join(ctx.roadmap.lane_keys)}", file=sys.stderr)
        return EXIT_USAGE
    if args.json:
        ids = ctx.ranked(views.select(ctx, lane=args.lane, states={"active"})) + \
            ctx.recurring_due(args.lane) + \
            ctx.ranked(views.select(ctx, lane=args.lane, states=set(views.STARTABLE)))
        _print(json.dumps([_node_json(ctx, i) for i in ids], indent=1, ensure_ascii=False))
    else:
        _print(views.ready_view(ctx, args.lane))
    return EXIT_OK


def _decisions(args, ctx):
    if args.json:
        _print(json.dumps([_node_json(ctx, i) for i in views.select(ctx, kind="decision", include_all=args.all)], indent=1, ensure_ascii=False))
    else:
        _print(views.decisions_view(ctx, args.all))
    return EXIT_OK


def _waiting(args, ctx):
    _print(views.waiting_view(ctx, args.who))
    return EXIT_OK


def _dead(args, ctx):
    if args.json:
        _print(json.dumps(views.dead_routes(ctx), indent=1, ensure_ascii=False))
    else:
        _print(views.dead_view(ctx))
    return EXIT_OK


def _tree(upward):
    def run(args, ctx):
        if args.id not in ctx.roadmap.nodes:
            print(f"unknown: {args.id}", file=sys.stderr)
            return EXIT_USAGE
        _print(views.tree(ctx, args.id, upward))
        return EXIT_OK
    return run


def _search(args, ctx):
    ids = views.search(ctx, args.text)
    _print(json.dumps([_node_json(ctx, i) for i in ids], indent=1, ensure_ascii=False) if args.json else views.listing(ctx, ids))
    return EXIT_OK


READERS = {"overview": _overview, "list": _list, "lane": _lane, "family": _family, "show": _show, "ready": _ready,
           "decisions": _decisions, "waiting": _waiting, "dead": _dead, "path": _tree(True), "impact": _tree(False),
           "search": _search}
