"""Text views for agents, from one screen to one node, and the generated INDEX.md."""
from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from . import graph, recurrence
from .check import notes_size_message
from .graph import Info, Rank
from .model import DEFAULT_PRIORITY, NOTES_LIMIT, PRIORITIES, Roadmap, is_external, natural_key

HIDDEN_BY_DEFAULT = frozenset({"done", "decided", "not-taken", "dropped"})
STARTABLE = frozenset({"ready", "open"})
NEXT_UP = 8  # how many ranked startable nodes the overview names
SETTLED_DAYS = 7  # the overview's "Settled recently": what closed in this many days, today included
SETTLED_SHOWN = 15
OUTCOME_CHARS = 140
INDEX_NEXT_UP = 15
RANK_HELP = "ranked by priority (its own, or inherited from open work that waits on it), then by how many open nodes wait on it"


class Context:
    """A roadmap with its computed states and ranks, shared by every view."""

    def __init__(self, roadmap: Roadmap, today: date):
        self.roadmap = roadmap
        self.today = today
        self.info: dict[str, Info] = graph.compute(roadmap, today)
        self.reverse = graph.dependents(roadmap)
        self.rank: dict[str, Rank] = graph.ranking(roadmap, self.info)
        self._effects: dict[str, dict] = {}

    def effects(self, decision_id: str) -> dict[str, dict[str, list[str]]]:
        """What each option of an open decision would cut and strand (graph.option_effects), cached."""
        if decision_id not in self._effects:
            self._effects[decision_id] = graph.option_effects(self.roadmap, self.today, decision_id, self.info)
        return self._effects[decision_id]

    def stranded(self) -> list[str]:
        return self.ordered(i for i, v in self.info.items() if v.state == "stranded")

    def state(self, node_id: str) -> str:
        info = self.info.get(node_id)
        if info:
            return info.state
        if is_external(node_id):
            return graph.external(self.roadmap, node_id).state or "unresolved"
        return "unknown"

    def title(self, node_id: str) -> str:
        node = self.roadmap.nodes.get(node_id)
        if node is not None:
            return node.get("title", "")
        return graph.external(self.roadmap, node_id).title if is_external(node_id) else ""

    def why_dead(self, node_id: str) -> str:
        return graph.why_dead(self.roadmap.nodes, node_id, self.roadmap.resolver)

    @property
    def date_label(self) -> str:
        return f"{self.today.isoformat()} ({self.roadmap.timezone or 'local time'})"

    def node(self, node_id: str) -> dict:
        return self.roadmap.nodes[node_id]

    def has_notes(self, node_id: str) -> bool:
        return self.roadmap.notes_path(node_id).exists()

    def ordered(self, ids) -> list[str]:
        """Lane order, then dependency depth inside the lane, then natural id."""
        ids = list(ids)
        lane_rank = {key: i for i, key in enumerate(self.roadmap.lane_keys)}
        levels = graph.depth(self.roadmap)
        return sorted(ids, key=lambda i: (lane_rank.get(self.node(i).get("lane"), 99), levels.get(i, 0), natural_key(i)))

    def ranked(self, ids) -> list[str]:
        """What to do first: priority, then most open work unblocked, then earliest due, then the lane order."""
        order = {i: n for n, i in enumerate(self.ordered(ids))}
        return sorted(order, key=lambda i: (graph.rank_key(self.node(i), self.rank.get(i)), order[i]))

    def recurring_due(self, lane: str | None = None) -> list[str]:
        """Recurring items with an open occurrence: earliest due date first, then priority, then lane order.
        They unblock nothing, so they are listed apart from the ranked work instead of sinking below it."""
        ids = [i for i, n in self.roadmap.nodes.items()
               if n.get("kind") == "recurring" and self.state(i) == "due" and (lane is None or n.get("lane") == lane)]
        order = {i: n for n, i in enumerate(self.ordered(ids))}
        prio = lambda i: PRIORITIES.index(self.rank[i].priority) if i in self.rank else len(PRIORITIES)  # noqa: E731
        return sorted(order, key=lambda i: (self.node(i).get("due") or "", prio(i), order[i]))

    def recurring(self) -> list[str]:
        """Every live recurring item, earliest due date first."""
        ids = [i for i, n in self.roadmap.nodes.items() if n.get("kind") == "recurring" and self.state(i) in graph.LIVE]
        order = {i: n for n, i in enumerate(self.ordered(ids))}
        return sorted(order, key=lambda i: (self.node(i).get("due") or "", order[i]))

    def notes_size(self, node_id: str) -> int:
        path = self.roadmap.notes_path(node_id)
        return len(path.read_text(encoding="utf-8", errors="replace")) if path.exists() else 0


# --------------------------------------------------------------------------- one-line forms

def priority_text(ctx: Context, node_id: str) -> str:
    """"P1" for a node's own priority, "P1 via OS78" for one inherited; empty for the default."""
    rank = ctx.rank.get(node_id)
    if rank is None or rank.priority == DEFAULT_PRIORITY:
        return ""
    return rank.priority + (f" via {rank.via}" if rank.via else "")

def option_effect_text(ctx: Context, decision_id: str, key: str | None) -> str:
    """What choosing one option does: the nodes its branch turns on, and for an open decision the live
    nodes it would close and those it would leave stranded."""
    parts = []
    turns_on = graph.option_unlocks(ctx.roadmap, decision_id).get(key) or []
    if turns_on:
        parts.append("turns on " + ", ".join(turns_on))
    effect = ctx.effects(decision_id).get(key) or {}
    if effect.get("cuts"):
        parts.append("closes " + ", ".join(effect["cuts"]))
    if effect.get("strands"):
        parts.append("STRANDS " + ", ".join(effect["strands"]))
    return ("  -> " + "; ".join(parts)) if parts else ""


def unmet_text(ctx: Context, node_id: str, with_dead: bool = True) -> str:
    info = ctx.info[node_id]
    parts = []
    if info.dead and with_dead:
        parts.append("stranded by " + ", ".join(f"{n}({ctx.state(n)})" for n in info.dead))
    if info.pending:
        parts.append("decision " + ", ".join(info.pending))
    if info.unmet:
        parts.append("needs " + ", ".join(f"{n}({ctx.state(n)})" for n in info.unmet))
    if info.reason:
        parts.append(info.reason)
    return "; ".join(parts)


def line(ctx: Context, node_id: str, with_lane: bool = False, ranked: bool = False) -> str:
    """One node on one line; `ranked` adds how many open nodes wait on it, the measure the ranked views sort by."""
    node = ctx.node(node_id)
    bits = [f"{node_id:<6} {ctx.state(node_id):<16} {node.get('title', '')}"]
    tail = []
    if with_lane:
        tail.append(f"[{node.get('lane')}]")
    priority = priority_text(ctx, node_id)
    if priority:
        tail.append(priority)
    if ranked and ctx.rank.get(node_id) and ctx.rank[node_id].unblocks:
        tail.append(f"unblocks {ctx.rank[node_id].unblocks}")
    if node.get("kind") == "recurring":
        tail.append(recurrence.describe(node.get("every")))
    if node.get("due") and ctx.state(node_id) not in HIDDEN_BY_DEFAULT:
        tail.append(f"due {node['due']}")
    if node.get("kind") == "ask":
        tail.append(f"asks {node.get('who')}")
    if node.get("commitment") in ("proposed", "exploratory"):
        tail.append(node["commitment"])
    extra = unmet_text(ctx, node_id)
    if extra:
        tail.append(extra)
    if ctx.has_notes(node_id):
        tail.append("+notes")
    if tail:
        bits.append("  " + " | ".join(tail))
    return "".join(bits)


def select(ctx: Context, lane=None, family=None, tag=None, states=None, kind=None, owner=None,
           who=None, include_all=False) -> list[str]:
    out = []
    for node_id, node in ctx.roadmap.nodes.items():
        state = ctx.state(node_id)
        if lane and node.get("lane") != lane:
            continue
        if family and family not in (node.get("families") or []):
            continue
        if tag and tag not in (node.get("tags") or []):
            continue
        if kind and node.get("kind") != kind:
            continue
        if owner and node.get("owner") != owner:
            continue
        if who and node.get("who") != who and node.get("decided_by") != who:
            continue
        if states:
            if state not in states:
                continue
        elif not include_all and state in HIDDEN_BY_DEFAULT:
            continue
        out.append(node_id)
    return ctx.ordered(out)


# --------------------------------------------------------------------------- views

def overview(ctx: Context) -> str:
    rm = ctx.roadmap
    states = Counter(ctx.info[i].state for i in rm.nodes)
    name = f" ({rm.name})" if rm.name else ""
    out = [f"{rm.title}{name}: {len(rm.nodes)} nodes in {len(rm.lanes)} lanes; states as of {ctx.date_label}",
           "states: " + ", ".join(f"{s} {states[s]}" for s in graph.STATES if states[s]), ""]
    header = f"{'lane':<11} {'ready':>5} {'active':>6} {'open-q':>6} {'waiting':>7} {'pending':>7} {'blocked':>7} {'done':>5}  start now"
    out.append(header)
    for lane in rm.lanes:
        ids = [i for i, n in rm.nodes.items() if n.get("lane") == lane["key"]]
        count = Counter(ctx.state(i) for i in ids)
        ready = ctx.ranked(i for i in ids if ctx.state(i) in STARTABLE)
        out.append(f"{lane['key']:<11} {count['ready']:>5} {count['active']:>6} {count['open']:>6} {count['waiting']:>7} "
                   f"{count['pending-decision']:>7} {count['blocked']:>7} {count['done'] + count['decided']:>5}  "
                   + " ".join(ready[:6]) + (" ..." if len(ready) > 6 else ""))
    stranded = ctx.stranded()
    if stranded:
        out += ["", f"Stranded, reconcile first ({len(stranded)}; `roadmap dead` says why): " + " ".join(stranded)]
    out += _settled_summary(ctx)
    startable = ctx.ranked(i for i in rm.nodes if ctx.state(i) in STARTABLE)
    if startable:
        out += ["", f"Next up, {RANK_HELP} (`roadmap ready` lists all {len(startable)}):"]
        out += ["  " + line(ctx, i, with_lane=True, ranked=True) for i in startable[:NEXT_UP]]
    out += _recurring_summary(ctx)
    decisions = ctx.ordered(i for i, n in rm.nodes.items() if n.get("kind") == "decision" and ctx.state(i) not in HIDDEN_BY_DEFAULT)
    out += ["", f"Open decisions ({len(decisions)}):"]
    out += [f"  {i:<5} {ctx.state(i):<16} {ctx.node(i).get('question', '')}" for i in decisions]
    asks = [i for i, n in rm.nodes.items() if n.get("kind") == "ask" and ctx.state(i) not in HIDDEN_BY_DEFAULT]
    by_who: dict[str, list[str]] = {}
    for i in asks:
        by_who.setdefault(ctx.node(i).get("who", "?"), []).append(i)
    out += ["", "Asks not yet answered, by who must act:"]
    for who in sorted(by_who):
        ids = sorted(by_who[who], key=natural_key)
        out.append(f"  {who:<14} " + " ".join(f"{i}({ctx.state(i)})" for i in ids))
    out += ["", "Next: `roadmap lane <lane>`, `roadmap show <ID>`, `roadmap ready`, `roadmap decisions`, `roadmap dead`; "
                "`roadmap guide` explains every command and rule."]
    return "\n".join(out)


def _recurring_summary(ctx: Context) -> list[str]:
    """The overview's recurring block: the occurrences due now, or when the next one opens. Empty without any."""
    live = ctx.recurring()
    if not live:
        return []
    due = ctx.recurring_due()
    if due:
        return ["", f"Recurring, due now ({len(due)}; `done <ID>` records one and schedules the next):"] + \
            ["  " + line(ctx, i, with_lane=True) for i in due]
    upcoming = sorted(live, key=lambda i: (str(recurrence.window_opens(ctx.node(i)) or ""), natural_key(i)))
    first = upcoming[0]
    opens = recurrence.window_opens(ctx.node(first))
    return ["", f"Recurring ({len(live)}): none due now; the next, {first} {ctx.node(first).get('title')}, "
                f"opens {opens.isoformat() if opens else '?'} (due {ctx.node(first).get('due')})"]


def _short(text: object, limit: int = OUTCOME_CHARS) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= limit else t[: limit - 3].rstrip() + "..."


def settled_recently(ctx: Context, days: int = SETTLED_DAYS) -> list[dict]:
    """What closed in the last `days` days (today included), newest first: decisions made, work and asks done,
    nodes dropped, recurring occurrences recorded. It is how a session starting in the project sees what changed
    since the last one, such as answers the owner gave elsewhere that another tool wrote here. Each entry
    carries the roadmap's own date (decided_on, done.on, dropped.on, last_done.on) and the outcome: the chosen option
    with its label and any answer, the evidence, or the reason."""
    out = []
    for node_id, node in ctx.roadmap.nodes.items():
        events = []
        if node.get("decided_on"):
            labels = {o.get("key"): o.get("label") for o in node.get("options") or []}
            chosen = node.get("chosen")
            outcome = (f"{chosen}: {labels[chosen]}" if chosen in labels
                       else chosen or ("none of the options" if labels and node.get("status") == "decided" else ""))
            if node.get("answer"):
                outcome = f"{outcome}; answer: {node['answer']}" if outcome else str(node["answer"])
            events.append(("decided", node["decided_on"], outcome, node.get("decided_by")))
        for field, what, detail in (("done", "done", "evidence"), ("dropped", "dropped", "reason"), ("last_done", "occurrence done", "evidence")):
            record = node.get(field) or {}
            if isinstance(record, dict) and record.get("on"):
                events.append((what, record["on"], record.get(detail) or "", None))
        for what, on, outcome, by in events:
            try:
                when = date.fromisoformat(str(on)[:10])
            except ValueError:
                continue
            if ctx.today - timedelta(days=days - 1) <= when <= ctx.today:
                out.append({"id": node_id, "kind": node.get("kind"), "what": what, "on": when.isoformat(), "title": node.get("title", ""),
                            "outcome": outcome, "by": by, "state": ctx.state(node_id)})
    order = {i: n for n, i in enumerate(ctx.ordered({e["id"] for e in out}))}
    return sorted(out, key=lambda e: (e["on"], -order[e["id"]]), reverse=True)


def _settled_summary(ctx: Context) -> list[str]:
    """The overview's "Settled recently" block; empty when nothing closed in the window."""
    settled = settled_recently(ctx)
    if not settled:
        return []
    lines = ["", f"Settled in the last {SETTLED_DAYS} days ({len(settled)}, newest first; read these before planning, "
                 "and `roadmap show <ID>` for the whole record):"]
    for e in settled[:SETTLED_SHOWN]:
        outcome = f" -> {_short(e['outcome'])}" if e["outcome"] else ""
        by = f" (by {e['by']})" if e["by"] else ""
        lines.append(f"  {e['id']:<6} {e['what']:<15} {e['on']}  {e['title']}{outcome}{by}")
    if len(settled) > SETTLED_SHOWN:
        lines.append(f"  ... and {len(settled) - SETTLED_SHOWN} more (`roadmap --json overview` lists them all)")
    return lines


def listing(ctx: Context, ids: list[str], group_by_lane: bool = True) -> str:
    if not ids:
        return "(nothing matches)"
    out, current = [], None
    for node_id in ids:
        lane = ctx.node(node_id).get("lane")
        if group_by_lane and lane != current:
            if current is not None:
                out.append("")
            out.append(f"## {lane}: {ctx.roadmap.lane_title(lane)}")
            current = lane
        out.append(line(ctx, node_id, with_lane=not group_by_lane))
    return "\n".join(out)


def ready_view(ctx: Context, lane: str | None = None) -> str:
    """Work in progress, then everything that can start now (work, asks to send, decisions to make), ranked."""
    active = ctx.ranked(select(ctx, lane=lane, states={"active"}))
    startable = ctx.ranked(select(ctx, lane=lane, states=set(STARTABLE)))
    due = ctx.recurring_due(lane)
    out = [f"## In progress ({len(active)})"]
    out += [line(ctx, i, with_lane=True, ranked=True) for i in active] or ["(nothing)"]
    if due:
        out += ["", f"## Recurring, due now ({len(due)}), earliest due first; `done <ID> --evidence ...` records "
                    f"one and schedules the next"]
        out += [line(ctx, i, with_lane=True) for i in due]
    out += ["", f"## Can start now ({len(startable)}), {RANK_HELP}"]
    out += [line(ctx, i, with_lane=True, ranked=True) for i in startable] or ["(nothing)"]
    return "\n".join(out)


def lane_view(ctx: Context, lane: str, include_all: bool) -> str:
    rm = ctx.roadmap
    entry = next(l for l in rm.lanes if l["key"] == lane)
    out = [f"# {lane}: {entry['title']}", entry["summary"]]
    notes = rm.lane_notes_path(lane)
    if notes.exists():
        out.append(f"Lane notes: {rm.rel(notes)}")
    ids = select(ctx, lane=lane, include_all=include_all)
    out += ["", listing(ctx, ids, group_by_lane=False)]
    hidden = [i for i, n in rm.nodes.items() if n.get("lane") == lane and i not in ids]
    if hidden:
        out += ["", f"Not shown ({len(hidden)} done, decided, not taken or dropped): "
                + " ".join(sorted(hidden, key=natural_key)) + "  (use --all)"]
    return "\n".join(out)


def family_view(ctx: Context, family: str, include_all: bool) -> str:
    rm = ctx.roadmap
    entry = rm.families[family]
    out = [f"# family {family}: {entry['title']}", entry["summary"]]
    notes = rm.family_notes_path(family)
    if notes.exists():
        out += ["", notes.read_text(encoding="utf-8").strip()]
    out += ["", listing(ctx, select(ctx, family=family, include_all=include_all))]
    return "\n".join(out)


def _ref_line(ctx: Context, node_id: str) -> str:
    node = ctx.roadmap.nodes.get(node_id)
    if node is None and is_external(node_id):
        found = graph.external(ctx.roadmap, node_id)
        return (f"{node_id} {found.title} [{found.state}]" if found.state
                else f"{node_id} [unresolved: {found.problem}]")
    if node is None:
        return f"{node_id} (unknown)"
    return f"{node_id} {node.get('title', '')} [{ctx.state(node_id)}]"


def show(ctx: Context, node_id: str, notes: bool = True) -> str:
    rm = ctx.roadmap
    node = ctx.node(node_id)
    info = ctx.info[node_id]
    meta = [f"kind {node['kind']}", f"lane {node.get('lane')}", f"status {node.get('status', '-')}", f"state {info.state}"]
    meta.append(f"commitment {node.get('commitment', 'committed')}")
    for key in ("owner", "who", "decided_by"):
        if node.get(key):
            meta.append(f"{key} {node[key]}")
    rank = ctx.rank.get(node_id)
    if node.get("priority"):
        meta.append(f"priority {node['priority']}")
    if rank and rank.via:
        meta.append(f"effective priority {rank.priority} via {rank.via}")
    dates = [f"created {node.get('created_on', '-')}", f"updated {node.get('updated_on', '-')}"]
    finished = graph.finished_on(rm.nodes, ctx.info, node_id)
    if finished and node.get("kind") == "milestone":
        dates.append(f"finished {finished} (its last need)")
    out = [f"{node_id}: {node.get('title')}", " | ".join(meta), " | ".join(dates), "",
           f"summary: {node.get('summary', '')}"]
    if node["kind"] == "decision":
        out.append(f"question: {node.get('question', '')}")
        for option in node.get("options") or []:
            mark = "*" if node.get("chosen") == option.get("key") else ("r" if node.get("recommendation") == option.get("key") else " ")
            text = f"  {mark} {option.get('key')}: {option.get('label')}"
            if option.get("note"):
                text += f" ({option['note']})"
            out.append(text + option_effect_text(ctx, node_id, option.get("key")))
        if node.get("options") and node.get("status") == "decided" and not node.get("chosen"):
            out.append("  * none of these: the answer says what was decided")
        if node.get("options"):
            out.append("  (* chosen, r recommended)")
        for key in ("answer", "decided_on", "revisit"):
            if node.get(key):
                out.append(f"{key}: {node[key]}")
    if node["kind"] == "recurring":
        lead = recurrence.lead_days(node)
        opens = recurrence.window_opens(node)
        out.append(f"recurs: {recurrence.describe(node.get('every'))}; each occurrence opens "
                   + (f"{lead} day{'s' if lead != 1 else ''} before it is due" if lead else "on its due date")
                   + ("" if node.get("lead") else " (the default)")
                   + (f"; the next opens {opens.isoformat()}" if opens else ""))
    for key, label in (("next", "next"), ("done_when", "done when"), ("not_before", "not before"),
                       ("due", "next due" if node["kind"] == "recurring" else "due"), ("sent_on", "sent on")):
        if node.get(key):
            out.append(f"{label}: {node[key]}")
    last = node.get("last_done")
    if isinstance(last, dict):
        out.append(f"last done: {last.get('on')}" + (f" (the occurrence due {last['due']})" if last.get("due") else "")
                   + f" - {last.get('evidence')}")
    if node.get("done"):
        out.append(f"done: {node['done'].get('on')} - {node['done'].get('evidence')}")
    if node.get("dropped"):
        out.append(f"dropped: {node['dropped'].get('on')} - {node['dropped'].get('reason')}")
    out.append("")
    needs = node.get("needs") or []
    out.append("needs: " + ("; ".join(_ref_line(ctx, n) for n in needs) if needs else "-"))
    for cond in node.get("when") or []:
        out.append(f"when: {cond['decision']} is {' or '.join(cond['is'])}  ({_ref_line(ctx, cond['decision'])})")
    for need in info.dead:
        out.append(f"stranded by: {need} {ctx.title(need)}: {ctx.why_dead(need)}")
    if info.dead:
        out.append(graph.RECONCILE[0].upper() + graph.RECONCILE[1:])
    if info.unmet or info.pending:
        out.append("waiting on: " + unmet_text(ctx, node_id, with_dead=False))
    unlocks = ctx.reverse.get(node_id, [])
    out.append("unlocks: " + ("; ".join(_ref_line(ctx, n) for n in unlocks) if unlocks else "-"))
    if rank and rank.unblocks:
        out.append(f"unblocks: {rank.unblocks} open node(s) wait on it, directly or through others (`roadmap impact {node_id}`)")
    if node.get("families"):
        fams = []
        for f in node["families"]:
            path = rm.family_notes_path(f)
            fams.append(f + (f" (notes: {rm.rel(path)})" if path.exists() else ""))
        out.append("families: " + ", ".join(fams))
    if node.get("tags"):
        out.append("tags: " + ", ".join(node["tags"]))
    if node.get("project"):
        out.append(f"project: {node['project']}")
    for ref in node.get("refs") or []:
        out.append(f"ref: {ref}")
    path = rm.notes_path(node_id)
    if path.exists():
        text = path.read_text(encoding="utf-8")
        oversize = len(text) > NOTES_LIMIT
        if oversize:
            out +=["", "WARNING " + notes_size_message(rm, rm.notes_rel(path), len(text))]
        if notes:
            out += ["", f"--- {rm.rel(path)}", text.strip()]
        else:
            out.append(f"notes: {rm.rel(path)}" + (f" ({len(text):,} characters)" if oversize else ""))
    return "\n".join(out)


def tree(ctx: Context, node_id: str, upward: bool) -> str:
    """Upward: what must happen first (unmet only). Downward: everything waiting on this node."""
    out = [_ref_line(ctx, node_id)]
    seen: set[str] = set()

    def children(i: str) -> list[str]:
        if is_external(i):
            return []  # another roadmap's chain: `roadmap --at <name> path <ID>` follows it
        if upward:
            info = ctx.info[i]
            return sorted(set(info.unmet) | set(info.pending), key=natural_key)
        return [d for d in ctx.reverse.get(i, []) if ctx.state(d) not in ("done", "dropped", "not-taken", "decided")]

    def walk(i: str, prefix: str) -> None:
        kids = children(i)
        for n, child in enumerate(kids):
            last = n == len(kids) - 1
            branch = "`- " if last else "|- "
            again = child in seen
            out.append(prefix + branch + _ref_line(ctx, child) + ("  (shown above)" if again else ""))
            if not again:
                seen.add(child)
                walk(child, prefix + ("   " if last else "|  "))

    walk(node_id, "")
    if len(out) == 1:
        out.append("  (nothing: " + ("every need is met)" if upward else "nothing open depends on it)"))
    return "\n".join(out)


def decisions_view(ctx: Context, include_all: bool) -> str:
    ids = select(ctx, kind="decision", include_all=include_all)
    if not ids:
        return "(no open decisions)"
    blocks = []
    for node_id in ids:
        node = ctx.node(node_id)
        lines = [line(ctx, node_id, with_lane=True), f"       question: {node.get('question', '')}"]
        for option in node.get("options") or []:
            lines.append(f"       - {option['key']}: {option['label']}" + option_effect_text(ctx, node_id, option["key"]))
        if not node.get("options"):
            lines.append("       (free answer)")
        blocked = ctx.reverse.get(node_id, [])
        if blocked:
            lines.append("       waiting on it: " + ", ".join(blocked))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def waiting_view(ctx: Context, who: str | None) -> str:
    rm = ctx.roadmap
    asks = [i for i, n in rm.nodes.items() if n.get("kind") == "ask" and ctx.state(i) not in HIDDEN_BY_DEFAULT
            and (who is None or n.get("who") == who)]
    by_who: dict[str, list[str]] = {}
    for i in asks:
        by_who.setdefault(ctx.node(i).get("who", "?"), []).append(i)
    if not by_who:
        return "(no open asks)"
    out = []
    for party in sorted(by_who):
        out.append(f"## {party}: {rm.parties.get(party, '')}")
        for i in ctx.ordered(by_who[party]):
            unlock = [d for d in ctx.reverse.get(i, []) if ctx.state(d) not in HIDDEN_BY_DEFAULT]
            out.append(line(ctx, i) + (f"  -> unblocks {', '.join(unlock)}" if unlock else ""))
        out.append("")
    return "\n".join(out).rstrip()


def dead_routes(ctx: Context) -> dict:
    """Everything that will never happen and what it touches: stranded live nodes, the branches each
    decision closed, dropped nodes, and the live nodes an open decision's option would strand."""
    rm = ctx.roadmap
    stranded = [{"id": i, "stranded_by": {n: ctx.why_dead(n) for n in ctx.info[i].dead}} for i in ctx.stranded()]
    closed = []
    for node_id in ctx.ordered(i for i, n in rm.nodes.items() if n.get("kind") == "decision"):
        decision = rm.nodes[node_id]
        if decision.get("status") not in ("decided", "dropped"):
            continue
        cut = [i for i, n in rm.nodes.items() if ctx.state(i) == "not-taken" and node_id in graph.closed_by(rm.nodes, n)]
        if cut:
            closed.append({"decision": node_id, "status": decision.get("status"), "chosen": decision.get("chosen"),
                           "on": decision.get("decided_on") or (decision.get("dropped") or {}).get("on"),
                           "not_taken": sorted(cut, key=natural_key)})
    dropped = [{"id": i, **(rm.nodes[i].get("dropped") or {})}
               for i in ctx.ordered(i for i in rm.nodes if rm.nodes[i].get("status") == "dropped")]
    at_risk = []
    for node_id in ctx.ordered(i for i, n in rm.nodes.items() if n.get("kind") == "decision" and n.get("status") == "open"):
        for key, effect in ctx.effects(node_id).items():
            if effect["strands"]:
                at_risk.append({"decision": node_id, "option": key, "strands": effect["strands"], "closes": effect["cuts"]})
    return {"stranded": stranded, "closed_by_decisions": closed, "dropped": dropped, "open_decisions_that_strand": at_risk}


def dead_view(ctx: Context) -> str:
    rm = ctx.roadmap
    data = dead_routes(ctx)
    title = ctx.title
    out = ["# Dead routes", "",
           "A node is dead when it is dropped or on a branch its decision did not take; it stays on record.",
           "A live node that needs a dead one, with nothing covering it, is stranded until someone reconciles it.", "",
           f"## Stranded: reconcile these ({len(data['stranded'])})"]
    if not data["stranded"]:
        out.append("- none")
    for entry in data["stranded"]:
        out.append(f"- {entry['id']} {title(entry['id'])} [{ctx.state(entry['id'])}]")
        for need, why in entry["stranded_by"].items():
            out.append(f"  needs {need} {title(need)}: {why}")
    if data["stranded"]:
        out.append("  To " + graph.RECONCILE + ".")
    out += ["", f"## Open decisions whose options would strand live nodes ({len(data['open_decisions_that_strand'])})"]
    if not data["open_decisions_that_strand"]:
        out.append("- none")
    for entry in data["open_decisions_that_strand"]:
        out.append(f"- {entry['decision']} = {entry['option']}: strands {', '.join(entry['strands'])}"
                   + (f" (closes {', '.join(entry['closes'])})" if entry["closes"] else ""))
    out += ["", f"## Branches closed by decisions ({len(data['closed_by_decisions'])})"]
    if not data["closed_by_decisions"]:
        out.append("- none")
    for entry in data["closed_by_decisions"]:
        how = ("was dropped" if entry["status"] != "decided"
               else f"chose {entry['chosen']}" if entry["chosen"] else "chose none of its options")
        out.append(f"- {entry['decision']} {title(entry['decision'])} {how} ({entry['on']}): not taken "
                   + "; ".join(f"{i} {title(i)}" for i in entry["not_taken"]))
    out += ["", f"## Dropped ({len(data['dropped'])})"]
    if not data["dropped"]:
        out.append("- none")
    for entry in data["dropped"]:
        tail = f", replaced by {entry['replaced_by']}" if entry.get("replaced_by") else ""
        out.append(f"- {entry['id']} {title(entry['id'])} ({entry.get('on', '')}{tail}): {entry.get('reason', '')}")
    return "\n".join(out)


def search(ctx: Context, text: str) -> list[str]:
    needle = text.lower()
    hits = []
    for node_id, node in ctx.roadmap.nodes.items():
        hay = " ".join(str(node.get(k, "")) for k in ("id", "title", "summary", "next", "question", "done_when", "answer"))
        hay += " " + " ".join(o.get("label", "") for o in node.get("options") or [] if isinstance(o, dict))
        path = ctx.roadmap.notes_path(node_id)
        if path.exists():
            hay += " " + path.read_text(encoding="utf-8")
        if needle in hay.lower():
            hits.append(node_id)
    return ctx.ordered(hits)


# --------------------------------------------------------------------------- INDEX.md

def index_line(ctx: Context, node_id: str) -> str:
    node = ctx.node(node_id)
    tail = []
    priority = priority_text(ctx, node_id)
    if priority:
        tail.append(priority)
    if node.get("kind") == "recurring":
        tail.append(recurrence.describe(node.get("every")))
    if node.get("due"):
        tail.append(f"due {node['due']}")
    if node.get("kind") == "ask":
        tail.append(f"asks {node.get('who')}")
    if node.get("commitment") in ("proposed", "exploratory"):
        tail.append(node["commitment"])
    extra = unmet_text(ctx, node_id)
    if extra:
        tail.append(extra)
    if ctx.has_notes(node_id):
        tail.append("+notes")
    return f"- {node_id} {ctx.state(node_id)}: {node.get('title')}" + (f" ({'; '.join(tail)})" if tail else "")


def _unblocks_text(ctx: Context, node_id: str) -> str:
    rank = ctx.rank.get(node_id)
    return f"unblocks {rank.unblocks}" if rank and rank.unblocks else ""


def index_md(ctx: Context) -> str:
    rm = ctx.roadmap
    states = Counter(ctx.info[i].state for i in rm.nodes)
    out = [
        f"# {rm.title} index",
        "",
        "Generated by `roadmap render` from `nodes/`; never edit it by hand.",
        "One line per node: id, computed state, title, then its priority when not the default and what it waits on.",
        "Run `roadmap show <ID>` for a node's full record and notes; `roadmap guide` explains every command and rule.",
        "",
        "States: " + ", ".join(f"{s} {states[s]}" for s in graph.STATES if states[s]) + ".",
        "",
        "## Stranded: reconcile first",
        "",
        "A stranded node needs a node that will never happen (dropped, or on a branch not taken); `roadmap dead` lists every dead route.",
        "",
    ]
    stranded = ctx.stranded()
    out += [f"- {i}: {ctx.node(i).get('title')} (stranded by " + ", ".join(
        f"{n}: {ctx.why_dead(n)}" for n in ctx.info[i].dead) + ")" for i in stranded] or ["- none"]
    startable = ctx.ranked(i for i in rm.nodes if ctx.state(i) in STARTABLE)
    out += ["", "## Next up", "", f"What can start now, {RANK_HELP}; `roadmap ready` lists all {len(startable)}.", ""]
    for i in startable[:INDEX_NEXT_UP]:
        tags = [t for t in (priority_text(ctx, i), _unblocks_text(ctx, i)) if t]
        out.append(f"- {i} {ctx.state(i)} [{ctx.node(i).get('lane')}]: {ctx.node(i).get('title')}"
                   + (f" ({'; '.join(tags)})" if tags else ""))
    if not startable:
        out.append("- nothing")
    recurring = ctx.recurring()
    if recurring:
        out += ["", "## Recurring", "",
                "Recurring items never finish: `done` records an occurrence and moves its due date on; earliest due first.", ""]
        for i in recurring:
            node = ctx.node(i)
            last = node.get("last_done") or {}
            out.append(f"- {i} {ctx.state(i)} [{node.get('lane')}]: {node.get('title')} "
                       f"({recurrence.describe(node.get('every'))}; due {node.get('due')}"
                       + (f"; last done {last['on']}" if last.get("on") else "") + ")")
    out += ["", "## Open decisions", ""]
    decisions = ctx.ordered(i for i, n in rm.nodes.items() if n.get("kind") == "decision" and ctx.state(i) not in HIDDEN_BY_DEFAULT)
    out += [f"- {i} {ctx.state(i)}: {ctx.node(i).get('question', '')}" for i in decisions] or ["- none"]
    out += ["", "## Asks not yet answered", ""]
    asks = ctx.ordered(i for i, n in rm.nodes.items() if n.get("kind") == "ask" and ctx.state(i) not in HIDDEN_BY_DEFAULT)
    out += [f"- {i} {ctx.state(i)}, asks {ctx.node(i).get('who')}: {ctx.node(i).get('title')}" for i in asks] or ["- none"]
    for lane in rm.lanes:
        ids = [i for i, n in rm.nodes.items() if n.get("lane") == lane["key"]]
        live = ctx.ordered(i for i in ids if ctx.state(i) not in HIDDEN_BY_DEFAULT)
        closed = ctx.ordered(i for i in ids if ctx.state(i) in HIDDEN_BY_DEFAULT)
        out += ["", f"## {lane['key']}: {lane['title']}", "", lane["summary"], ""]
        out += [index_line(ctx, i) for i in live] or ["- nothing open"]
        if closed:
            out += ["", "Closed: " + "; ".join(f"{i} {ctx.node(i).get('title')} ({ctx.state(i)})" for i in closed) + "."]
    return "\n".join(out) + "\n"
