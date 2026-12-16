"""Computed states and graph traversal.

A node's state is derived, never stored: only its lifecycle `status` lives in its file.
Edges point from a node to what it needs: `needs` ids and the decisions named in `when`.

A dead node (dropped, or on a branch its decision did not take) will never happen. A live node that
needs one is stranded unless the need is covered: the dependent also needs a live node on another
branch of the same decision, or the decision itself (a need that applies only on that branch), or,
for a dropped need, the node recorded as its replacement. A stranded node is a dead route reaching
into live work, so someone must reconcile it.

A need may name a node in another registered roadmap (`home-renovation:W40`, links.py). The roadmap's `resolver`
answers its state: done or decided meets the need, dropped or not taken strands the node (no covering
applies across roadmaps), and anything else, an unresolvable reference included, leaves it waiting.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from types import SimpleNamespace

from . import recurrence
from .model import DEFAULT_PRIORITY, PRIORITIES, Roadmap, is_external, natural_key, valid_day

# States, in the order views list them.
STATES = (
    "active", "ready", "due", "open", "stranded", "scheduled", "waiting", "pending-decision", "blocked",
    "done", "decided", "not-taken", "dropped",
)
STATE_HELP = {
    "active": "work in progress, or an ask that has been sent",
    "ready": "can start now (an ask: can be sent now)",
    "due": "a recurring item whose next occurrence is open (its due date is near or past): do it, then `done` schedules the next",
    "open": "a decision that can be made now",
    "stranded": "needs a node that will never happen (dropped, or on a branch not taken) and nothing covers it: reconcile it",
    "scheduled": "cannot start before a date: its not_before, or for a recurring item the day its next occurrence opens",
    "waiting": "every unmet need is someone else's ask or a decision",
    "pending-decision": "its branch depends on a decision not yet made",
    "blocked": "an unmet need is work or a milestone",
    "done": "finished (a milestone: every need satisfied)",
    "decided": "a decision that has been made",
    "not-taken": "on a branch its decision did not choose",
    "dropped": "will not be done, with a reason",
}
SATISFIED = frozenset({"done", "decided", "not-taken", "dropped"})
DEAD = frozenset({"not-taken", "dropped"})
LIVE = frozenset({"active", "ready", "due", "open", "stranded", "scheduled", "waiting", "pending-decision", "blocked"})
EXTERNAL_KINDS = frozenset({"ask", "decision"})
RECONCILE = ("reconcile it: replace or remove the need, put this node on the same branch (`when`), "
             "drop it, or add a decision that settles it")


@dataclass(frozen=True)
class External:
    """A node in another roadmap, as a need sees it. `state` is None when it cannot be resolved (`problem` says why)."""

    ref: str
    state: str | None
    title: str = ""
    why: str = ""                # why it will never happen, when it is dead
    problem: str = ""
    href: str | None = None      # its roadmap's HTML view, for links
    kind: str = ""


def external(roadmap, ref: str) -> External:
    """Resolve `name:ID` through the roadmap's resolver; unresolved when it has none."""
    resolver = getattr(roadmap, "resolver", None)
    if resolver is None:
        return External(ref, None, problem="this roadmap is not read through the catalog, so other roadmaps cannot be resolved")
    return resolver(ref)


def scratch(roadmap, nodes: dict) -> SimpleNamespace:
    """A stand-in roadmap with other nodes and the same resolver, for computing trial states."""
    return SimpleNamespace(nodes=nodes, resolver=getattr(roadmap, "resolver", None))


@dataclass
class Info:
    state: str
    unmet: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)  # open decisions in `when`
    reason: str = ""
    dead: list[str] = field(default_factory=list)  # needs that will never happen and nothing covers


def edges(node: dict) -> list[str]:
    """Ids this node depends on: its needs, then the decisions its branch conditions name."""
    out = [n for n in node.get("needs") or [] if isinstance(n, str)]
    for cond in node.get("when") or []:
        if isinstance(cond, dict) and isinstance(cond.get("decision"), str):
            out.append(cond["decision"])
    return out


def closed_by(nodes: dict, node: dict) -> list[str]:
    """The decisions whose outcome closes this node's branch: decided another way, or dropped."""
    out = []
    for cond in node.get("when") or []:
        if not isinstance(cond, dict):
            continue
        decision = nodes.get(cond.get("decision"))
        if decision is None:
            continue
        status = decision.get("status")
        if status == "dropped" or (status == "decided" and decision.get("chosen") not in (cond.get("is") or [])):
            out.append(decision["id"])
    return out


class Evaluator:
    """Computes node states on demand, each once: `info(id)` evaluates only what that node depends on, which
    is how a need on another roadmap is answered without computing that whole roadmap (links.Resolver)."""

    def __init__(self, roadmap, today: date):
        self.roadmap = roadmap
        self.nodes = roadmap.nodes
        self.today = today
        self.memo: dict[str, Info] = {}
        self.visiting: set[str] = set()

    def branch(self, node: dict) -> tuple[bool, list[str]]:
        """(not_taken, pending decisions) for the node's `when` conditions."""
        pending = []
        for cond in node.get("when") or []:
            if not isinstance(cond, dict):
                continue
            decision = self.nodes.get(cond.get("decision"))
            if decision is not None and decision.get("status") not in ("decided", "dropped"):
                pending.append(decision["id"])
        return bool(closed_by(self.nodes, node)), pending

    def covered(self, node: dict, need_id: str) -> bool:
        """Whether a dead need is accounted for, so the dependent is not stranded by it."""
        nodes = self.nodes
        need = nodes[need_id]
        needs = [n for n in node.get("needs") or [] if isinstance(n, str) and n != need_id]
        if need.get("status") == "dropped":
            replacement = (need.get("dropped") or {}).get("replaced_by")
            return isinstance(replacement, str) and replacement in needs
        deciders = set(closed_by(nodes, need))
        for other in needs:
            if other not in nodes:
                continue
            state = self.info(other).state
            if other in deciders and state == "decided":
                return True  # the dependent needs the decision itself: this need applied only on that branch
            if state in DEAD:
                continue
            branches = {c.get("decision") for c in nodes[other].get("when") or [] if isinstance(c, dict)}
            if branches & deciders:
                return True  # the dependent also needs the alternative its decision took
        return False

    def info(self, node_id: str) -> Info:
        if node_id in self.memo:
            return self.memo[node_id]
        node = self.nodes.get(node_id)
        if node is None:
            return Info("blocked", reason="unknown id")
        if node_id in self.visiting:
            return Info("blocked", reason="cycle")
        self.visiting.add(node_id)
        try:
            found = self.evaluate(node)
        finally:
            self.visiting.discard(node_id)
        self.memo[node_id] = found
        return found

    def evaluate(self, node: dict) -> Info:
        nodes, today = self.nodes, self.today
        kind, status = node.get("kind"), node.get("status")
        if status == "dropped":
            return Info("dropped")
        not_taken, pending = self.branch(node)
        if not_taken and status != "done":
            return Info("not-taken")
        if kind == "decision" and status == "decided":
            return Info("decided")
        if kind != "milestone" and status == "done":
            return Info("done")
        needs = [n for n in node.get("needs") or [] if isinstance(n, str) and not is_external(n)]
        unmet = sorted((n for n in needs if self.info(n).state not in SATISFIED), key=natural_key)
        dead = sorted((n for n in needs if n in nodes and self.info(n).state in DEAD and not self.covered(node, n)),
                      key=natural_key)
        for ref in (n for n in node.get("needs") or [] if is_external(n)):
            state = external(self.roadmap, ref).state
            if state in DEAD:
                dead.append(ref)
            elif state not in SATISFIED:
                unmet.append(ref)
        if dead:
            return Info("stranded", unmet, pending, reason="", dead=dead)
        if kind == "milestone" and not unmet and not pending:
            return Info("done")
        if pending:
            return Info("pending-decision", unmet, pending)
        if unmet:
            others = all(is_external(n) or nodes.get(n, {}).get("kind") in EXTERNAL_KINDS for n in unmet)
            return Info("waiting" if others else "blocked", unmet)
        if kind == "decision":
            return Info("open")
        not_before = node.get("not_before")
        if isinstance(not_before, str) and valid_day(not_before) and date.fromisoformat(not_before) > today:
            return Info("scheduled", reason=f"not before {not_before}")
        if kind == "recurring":
            opens = recurrence.window_opens(node)
            if opens is not None and opens > today:
                return Info("scheduled", reason=f"opens {opens.isoformat()}")
            return Info("due")
        return Info("active" if status == "active" else "ready")


def compute(roadmap: Roadmap, today: date) -> dict[str, Info]:
    """Every node's state."""
    evaluator = Evaluator(roadmap, today)
    for node_id in roadmap.nodes:
        evaluator.info(node_id)
    return evaluator.memo


def why_dead(nodes: dict, node_id: str, resolver=None) -> str:
    """One line on why a dead node will never happen; `resolver` answers for a node in another roadmap."""
    if is_external(node_id):
        found = resolver(node_id) if resolver else None
        return (found.why or found.state or "unresolved") if found else "in another roadmap"
    node = nodes.get(node_id) or {}
    if node.get("status") == "dropped":
        record = node.get("dropped") or {}
        text = f"dropped {record.get('on', '')}".rstrip()
        if record.get("replaced_by"):
            text += f", replaced by {record['replaced_by']}"
        return text + (f": {record['reason']}" if record.get("reason") else "")
    parts = []
    for decision_id in closed_by(nodes, node):
        decision = nodes[decision_id]
        if decision.get("status") == "dropped":
            parts.append(f"{decision_id} was dropped")
        else:
            parts.append(f"{decision_id} chose {decision['chosen']}" if decision.get("chosen")
                         else f"{decision_id} chose none of its options")
    return "not taken: " + "; ".join(parts) if parts else "not taken"


def option_effects(roadmap: Roadmap, today: date, decision_id: str,
                   base: dict[str, Info] | None = None) -> dict[str, dict[str, list[str]]]:
    """For an open decision with options, what choosing each option would do: the live nodes it would
    close (`cuts`) and the live nodes outside them it would leave stranded (`strands`)."""
    decision = roadmap.nodes.get(decision_id) or {}
    if decision.get("kind") != "decision" or decision.get("status") != "open":
        return {}
    base = base if base is not None else compute(roadmap, today)
    out: dict[str, dict[str, list[str]]] = {}
    for option in decision.get("options") or []:
        key = option.get("key") if isinstance(option, dict) else None
        if not key:
            continue
        trial_nodes = dict(roadmap.nodes)
        trial_nodes[decision_id] = {**decision, "status": "decided", "chosen": key, "decided_on": today.isoformat()}
        trial = compute(scratch(roadmap, trial_nodes), today)
        cuts = [i for i, v in trial.items() if v.state == "not-taken" and base[i].state in LIVE]
        strands = [i for i, v in trial.items() if v.state == "stranded" and base[i].state != "stranded"]
        out[key] = {"cuts": sorted(cuts, key=natural_key), "strands": sorted(strands, key=natural_key)}
    return out


def steps(info: dict[str, Info]) -> dict[str, int | None]:
    """How far each live node is from being able to move: 0 when nothing it needs is still open (in
    progress, ready, a decision to make, scheduled), otherwise one more than the furthest of its unmet
    needs and pending decisions. None for a closed node. The HTML view's rows."""
    memo: dict[str, int | None] = {}
    visiting: set[str] = set()

    def visit(node_id: str) -> int | None:
        if node_id in memo:
            return memo[node_id]
        found = info.get(node_id)
        if found is None or found.state not in LIVE:
            return None
        ahead = found.unmet + found.pending
        if node_id in visiting or not ahead:
            return 0
        visiting.add(node_id)
        try:
            further = [d for d in (visit(t) for t in ahead) if d is not None]
            result = 1 + max(further, default=0)
        finally:
            visiting.discard(node_id)
        memo[node_id] = result
        return result

    return {node_id: visit(node_id) for node_id in info}


@dataclass(frozen=True)
class Rank:
    """How much a live node matters now: its effective priority and how much open work waits on it."""

    priority: str           # its own priority, or a higher one inherited from an open node that waits on it
    via: str | None         # the open node the priority is inherited from; None when it is the node's own
    unblocks: int           # open nodes that wait on it, directly or through others


def own_priority(node: dict) -> str:
    value = node.get("priority")
    return value if value in PRIORITIES else DEFAULT_PRIORITY


def ranking(roadmap: Roadmap, info: dict[str, Info]) -> dict[str, Rank]:
    """Rank every live node. Work that an urgent node waits on is as urgent as that node, so a node's
    effective priority is the highest among its own and those of every open node that waits on it,
    directly or through others; `unblocks` counts those open nodes. Edges are needs and the decisions
    named in `when`, followed only through live nodes: closed work no longer waits on anything."""
    nodes = roadmap.nodes
    live = {i for i, v in info.items() if v.state in LIVE and i in nodes}
    waits_on: dict[str, list[str]] = {i: [] for i in live}
    for node_id in live:
        for target in edges(nodes[node_id]):
            if target in live and target != node_id:
                waits_on[target].append(node_id)
    memo: dict[str, frozenset[str]] = {}
    visiting: set[str] = set()

    def waiting(node_id: str) -> frozenset[str]:
        if node_id in memo:
            return memo[node_id]
        if node_id in visiting:
            return frozenset()  # a cycle, which `check` reports as an error
        visiting.add(node_id)
        out: set[str] = set()
        for dependent in waits_on[node_id]:
            out.add(dependent)
            out |= waiting(dependent)
        visiting.discard(node_id)
        out.discard(node_id)
        memo[node_id] = frozenset(out)
        return memo[node_id]

    order = {p: i for i, p in enumerate(PRIORITIES)}
    out: dict[str, Rank] = {}
    for node_id in live:
        below = waiting(node_id)
        own = own_priority(nodes[node_id])
        best, via = own, None
        for other in sorted(below, key=natural_key):
            theirs = own_priority(nodes[other])
            if order[theirs] < order[best]:
                best, via = theirs, other
        out[node_id] = Rank(best, via, len(below))
    return out


def rank_key(node: dict, rank: Rank | None) -> tuple:
    """Sort key for what to do next: priority, then the most open work unblocked, then the earliest due date."""
    if rank is None:
        return (len(PRIORITIES), 0, "9999-12-31")
    return (PRIORITIES.index(rank.priority), -rank.unblocks, node.get("due") or "9999-12-31")


def finished_on(nodes: dict, info: dict[str, Info], node_id: str) -> str | None:
    """The date a closed node finished: done, decided or dropped on, or for a done milestone the latest
    date among its needs. None for a live node or one with no recorded date."""
    seen: set[str] = set()

    def date_of(i: str) -> str | None:
        node = nodes.get(i) or {}
        if i in seen:
            return None
        seen.add(i)
        for value in ((node.get("done") or {}).get("on"), node.get("decided_on"), (node.get("dropped") or {}).get("on")):
            if isinstance(value, str) and value:
                return value
        if node.get("kind") == "milestone" and info.get(i) and info[i].state == "done":
            dates = [d for d in (date_of(n) for n in node.get("needs") or []) if d]
            return max(dates) if dates else None
        return None

    if info.get(node_id) is None or info[node_id].state in LIVE:
        return None
    return date_of(node_id)


def dependents(roadmap: Roadmap) -> dict[str, list[str]]:
    """Reverse edges: for each id, the nodes that need it or branch on it."""
    out: dict[str, list[str]] = {node_id: [] for node_id in roadmap.nodes}
    for node_id, node in roadmap.nodes.items():
        for target in edges(node):
            if not is_external(target):
                out.setdefault(target, []).append(node_id)
    for ids in out.values():
        ids.sort(key=natural_key)
    return out


def option_unlocks(roadmap: Roadmap, decision_id: str) -> dict[str, list[str]]:
    """For a decision, the nodes whose branch each option turns on."""
    out: dict[str, list[str]] = {}
    for node_id, node in roadmap.nodes.items():
        for cond in node.get("when") or []:
            if isinstance(cond, dict) and cond.get("decision") == decision_id:
                for key in cond.get("is") or []:
                    out.setdefault(key, []).append(node_id)
    for ids in out.values():
        ids.sort(key=natural_key)
    return out


def find_cycles(roadmap: Roadmap) -> list[list[str]]:
    """Every elementary cycle found by a depth-first search, each reported once."""
    color: dict[str, int] = {}
    stack: list[str] = []
    cycles: list[list[str]] = []
    seen: set[tuple] = set()

    def dfs(node_id: str) -> None:
        color[node_id] = 1
        stack.append(node_id)
        for target in edges(roadmap.nodes[node_id]):
            if target not in roadmap.nodes:
                continue
            if color.get(target) == 1:
                cycle = stack[stack.index(target):]
                key = tuple(sorted(cycle))
                if key not in seen:
                    seen.add(key)
                    cycles.append(cycle + [target])
            elif color.get(target) is None:
                dfs(target)
        stack.pop()
        color[node_id] = 2

    for node_id in sorted(roadmap.nodes, key=natural_key):
        if color.get(node_id) is None:
            dfs(node_id)
    return cycles


def depth(roadmap: Roadmap, ids: set[str] | None = None) -> dict[str, int]:
    """Longest dependency chain below each node, counting only nodes in `ids`."""
    ids = set(roadmap.nodes) if ids is None else ids
    memo: dict[str, int] = {}
    visiting: set[str] = set()

    def visit(node_id: str) -> int:
        if node_id in memo:
            return memo[node_id]
        if node_id in visiting:
            return 0
        visiting.add(node_id)
        below = [visit(t) + 1 for t in edges(roadmap.nodes[node_id]) if t in ids and t in roadmap.nodes]
        visiting.discard(node_id)
        memo[node_id] = max(below, default=0)
        return memo[node_id]

    for node_id in ids:
        visit(node_id)
    return memo


def topo_order(roadmap: Roadmap, ids: list[str]) -> list[str]:
    """Ids ordered so needs come first, ties by natural id."""
    levels = depth(roadmap, set(ids))
    return sorted(ids, key=lambda i: (levels.get(i, 0), natural_key(i)))


def upstream(roadmap: Roadmap, node_id: str) -> set[str]:
    seen: set[str] = set()
    todo = list(edges(roadmap.nodes.get(node_id, {})))
    while todo:
        current = todo.pop()
        if current in seen or current not in roadmap.nodes:
            continue
        seen.add(current)
        todo.extend(edges(roadmap.nodes[current]))
    return seen


def downstream(roadmap: Roadmap, node_id: str) -> set[str]:
    reverse = dependents(roadmap)
    seen: set[str] = set()
    todo = list(reverse.get(node_id, []))
    while todo:
        current = todo.pop()
        if current in seen:
            continue
        seen.add(current)
        todo.extend(reverse.get(current, []))
    return seen
