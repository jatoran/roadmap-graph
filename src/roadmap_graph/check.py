"""The verifier: every rule a roadmap edit must keep. Errors fail `check`; warnings are reported."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import clock, graph, recurrence
from .model import (COMMITMENTS, DATE_FIELDS, DEFAULT_PRIORITY, EXTERNAL_RE, ID_RE, KEY_RE, KIND_FIELDS, KINDS,
                    LIST_FIELDS, NOTES_DIR, NOTES_LIMIT, PRIORITIES, REQUIRED, SCHEMA, SOFT_LIMITS, STATUSES,
                    STATUSLESS, STRING_FIELDS, Roadmap, dump, is_external, natural_key, valid_day,
                    valid_day_or_month)

# Work in these states can be picked up now, so it must say when it is finished; a recurring item must say
# what finishes one occurrence.
NEEDS_DONE_WHEN = {"work": frozenset({"active", "ready", "scheduled"}), "recurring": frozenset({"due", "scheduled"})}


@dataclass(frozen=True)
class Issue:
    level: str  # "error" | "warning"
    where: str  # node id, file, or "registry"
    message: str

    def line(self) -> str:
        return f"{self.level.upper():7} {self.where}: {self.message}"


def check(roadmap: Roadmap, today: date, views: bool = True, notes_override: set[str] | None = None,
          notes_text: dict[str, str] | None = None) -> list[Issue]:
    """Every issue in the roadmap. `notes_override` lists note files (relative to notes/) as an edit will leave them,
    and `notes_text` gives the contents an edit is about to write to some of them."""
    issues: list[Issue] = []
    err = lambda where, msg: issues.append(Issue("error", where, msg))  # noqa: E731
    warn = lambda where, msg: issues.append(Issue("warning", where, msg))  # noqa: E731

    for problem in roadmap.problems:
        err(problem.path, problem.message)
    issues.extend(formatting_issues(roadmap))
    _check_registry(roadmap, err, warn)
    for node_id in sorted(roadmap.nodes, key=natural_key):
        _check_node(roadmap, roadmap.nodes[node_id], err, warn)
    for cycle in graph.find_cycles(roadmap):
        err(cycle[0], "dependency cycle: " + " -> ".join(cycle))
    if not any(i.level == "error" for i in issues):
        _check_consistency(roadmap, today, err, warn)
    _check_notes(roadmap, err, notes_override)
    _check_notes_size(roadmap, warn, notes_override, notes_text)
    _check_usage(roadmap, warn)
    if views and not any(i.level == "error" for i in issues):
        from . import render
        for name, text in render.render_all(roadmap, today).items():
            path = roadmap.views_path(name)
            current = path.read_text(encoding="utf-8") if path.exists() else None
            if current != text:
                err(f"views/{name}", "out of date: run `roadmap render`")
    return issues


# --------------------------------------------------------------------------- registry

def _check_registry(roadmap: Roadmap, err, warn) -> None:
    reg = roadmap.registry
    if not reg:
        return
    if reg.get("schema") != SCHEMA:
        err("registry", f'schema must be "{SCHEMA}"')
    for key in ("title", "timezone", "refs_root"):
        if key in reg and (not isinstance(reg[key], str) or not reg[key]):
            err("registry", f"{key} must be a non-empty string")
    if isinstance(reg.get("timezone"), str) and reg["timezone"] and not clock.known(reg["timezone"]):
        err("registry", f"timezone {reg['timezone']!r} is not a known time zone (an IANA name, such as Europe/London)")
    if not roadmap.refs_root.is_dir():
        warn("registry", f"refs_root {reg.get('refs_root', '..')!r} is not a folder ({roadmap.refs_root.as_posix()}); "
                         f"project and refs paths are relative to it")
    lanes = reg.get("lanes")
    if not isinstance(lanes, list) or not lanes:
        err("registry", "lanes must be a non-empty list")
    else:
        seen = set()
        for lane in lanes:
            key = lane.get("key") if isinstance(lane, dict) else None
            if not isinstance(key, str) or not KEY_RE.match(key):
                err("registry", f"lane key {key!r} must be kebab-case")
                continue
            if key in seen:
                err("registry", f"duplicate lane {key}")
            seen.add(key)
            if not lane.get("title") or not lane.get("summary"):
                err("registry", f"lane {key} needs a title and a summary")
    for section in ("families", "tags", "parties", "prefixes"):
        value = reg.get(section)
        if not isinstance(value, dict):
            err("registry", f"{section} must be an object")
            continue
        for key, entry in value.items():
            pattern = re.compile(r"^[A-Z]+$") if section == "prefixes" else KEY_RE
            if not pattern.match(key):
                err("registry", f"{section} key {key!r} is not allowed")
            if section == "families" and (not isinstance(entry, dict) or not entry.get("title") or not entry.get("summary")):
                err("registry", f"family {key} needs a title and a summary")
            if section == "prefixes":
                kinds = entry.get("kinds") if isinstance(entry, dict) else None
                if not isinstance(kinds, list) or not kinds or any(k not in KINDS for k in kinds):
                    err("registry", f"prefix {key} needs kinds drawn from {', '.join(KINDS)}")
            if section in ("tags", "parties") and (not isinstance(entry, str) or not entry):
                err("registry", f"{section[:-1]} {key} needs a description")


# --------------------------------------------------------------------------- one node

def _check_node(roadmap: Roadmap, node: dict, err, warn) -> None:
    node_id = node["id"]
    path = roadmap.files.get(node_id)
    if path is not None and path.stem != node_id:
        err(node_id, f"file name {path.name} must be {node_id}.json")
    match = ID_RE.match(node_id)
    if not match:
        err(node_id, "id must be capital letters followed by digits, such as OS36 or Q03")
    kind = node.get("kind")
    if kind not in KINDS:
        err(node_id, f"kind must be one of {', '.join(KINDS)}")
        return
    if match:
        prefix = roadmap.prefixes.get(match.group(1))
        if prefix is None:
            err(node_id, f"prefix {match.group(1)} is not in the registry")
        elif kind not in prefix.get("kinds", []):
            err(node_id, f"prefix {match.group(1)} is for {', '.join(prefix['kinds'])}, not {kind}")
    for key in sorted(set(node) - KIND_FIELDS[kind]):
        err(node_id, f"field {key!r} is not allowed on a {kind}")
    for key in REQUIRED[kind]:
        if node.get(key) in (None, "", []):
            err(node_id, f"{key} is required")
    for key in STRING_FIELDS & set(node):
        if not isinstance(node[key], str):
            err(node_id, f"{key} must be a string")
    for key in LIST_FIELDS & set(node):
        value = node[key]
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            err(node_id, f"{key} must be a list of non-empty strings")
        elif len(set(value)) != len(value):
            err(node_id, f"{key} repeats an entry")
    for key, limit in SOFT_LIMITS.items():
        if isinstance(node.get(key), str) and len(node[key]) > limit:
            warn(node_id, f"{key} is {len(node[key])} characters (keep it under {limit}; move detail to notes/{node_id}.md)")
    for key in DATE_FIELDS & set(node):
        if not valid_day(node[key]):
            err(node_id, f"{key} must be a date, YYYY-MM-DD")

    status = node.get("status")
    if status is not None and status not in STATUSES[kind]:
        allowed = ", ".join(STATUSES[kind]) if kind not in STATUSLESS else "absent, or dropped"
        err(node_id, f"status {status!r} is not valid for a {kind} (allowed: {allowed})")
    if node.get("commitment") is not None and node["commitment"] not in COMMITMENTS:
        err(node_id, f"commitment must be one of {', '.join(COMMITMENTS)}")
    if node.get("commitment") == "committed":
        warn(node_id, 'commitment "committed" is the default; omit it')
    if node.get("priority") is not None and node["priority"] not in PRIORITIES:
        err(node_id, f"priority must be one of {', '.join(PRIORITIES)} (omitted means {DEFAULT_PRIORITY})")
    if node.get("priority") == DEFAULT_PRIORITY:
        warn(node_id, f'priority "{DEFAULT_PRIORITY}" is the default; omit it')
    created, updated = node.get("created_on"), node.get("updated_on")
    if valid_day(created) and valid_day(updated) and updated < created:
        err(node_id, f"updated_on {updated} is before created_on {created}; when backdating, set both in one "
                     f"`roadmap set {node_id} created_on=... updated_on=...`")
    not_before, due = node.get("not_before"), node.get("due")
    if valid_day(not_before) and valid_day(due) and due < not_before:
        warn(node_id, f"due {due} is before not_before {not_before}: it cannot start until after it is due")

    lane = node.get("lane")
    if isinstance(lane, str) and lane not in roadmap.lane_keys:
        err(node_id, f"lane {lane!r} is not in the registry")
    for key in node.get("families") or []:
        if key not in roadmap.families:
            err(node_id, f"family {key!r} is not in the registry")
    for key in node.get("tags") or []:
        if key not in roadmap.tags:
            err(node_id, f"tag {key!r} is not in the registry")
    for key in ("owner", "who", "decided_by"):
        if isinstance(node.get(key), str) and node[key] not in roadmap.parties:
            err(node_id, f"{key} {node[key]!r} is not a registry party")

    for target in node.get("needs") or []:
        if is_external(target):
            if not EXTERNAL_RE.match(target):
                err(node_id, f"needs {target}: a need on another roadmap is <name>:<ID>, such as home-renovation:W40")
        elif target == node_id:
            err(node_id, "needs itself")
        elif target not in roadmap.nodes:
            err(node_id, f"needs unknown node {target}")
        elif roadmap.nodes[target].get("kind") == "recurring":
            err(node_id, f"needs {target}, a recurring item: it never finishes, so nothing may need it; "
                         f"need the work that sets it up instead")
    replacement = (node.get("dropped") or {}).get("replaced_by") if isinstance(node.get("dropped"), dict) else None
    if replacement is not None:
        if not isinstance(replacement, str) or replacement not in roadmap.nodes:
            err(node_id, f"dropped.replaced_by names unknown node {replacement}")
        elif replacement == node_id:
            err(node_id, "dropped.replaced_by names itself")
    _check_when(roadmap, node, err)
    _check_lifecycle(node, kind, status, err)
    if kind == "decision":
        _check_decision(node, err)
    if kind == "recurring":
        _check_recurring(node, err)
    if kind == "milestone" and not node.get("needs"):
        err(node_id, "a milestone needs at least one node; it is done when they all are")
    _check_paths(roadmap, node, warn)


def _check_when(roadmap: Roadmap, node: dict, err) -> None:
    node_id = node["id"]
    when = node.get("when")
    if when is None:
        return
    if not isinstance(when, list) or not when:
        err(node_id, "when must be a non-empty list of {decision, is}")
        return
    for cond in when:
        if not isinstance(cond, dict) or set(cond) != {"decision", "is"}:
            err(node_id, "each when entry is exactly {\"decision\": id, \"is\": [option keys]}")
            continue
        decision = roadmap.nodes.get(cond["decision"])
        if decision is None:
            err(node_id, f"when names unknown node {cond['decision']}")
            continue
        if decision.get("kind") != "decision":
            err(node_id, f"when names {cond['decision']}, which is not a decision")
            continue
        keys = {o.get("key") for o in decision.get("options") or [] if isinstance(o, dict)}
        values = cond["is"]
        if not isinstance(values, list) or not values:
            err(node_id, f"when {cond['decision']} needs at least one option key")
            continue
        for value in values:
            if value not in keys:
                err(node_id, f"when {cond['decision']} names option {value!r}, which it does not offer")


def _check_lifecycle(node: dict, kind: str, status, err) -> None:
    node_id = node["id"]
    done, dropped = node.get("done"), node.get("dropped")
    if status == "done":
        if not isinstance(done, dict) or set(done) - {"on", "evidence"}:
            err(node_id, 'a done node needs "done": {"on": date, "evidence": text}')
        else:
            if not valid_day_or_month(done.get("on", "")):
                err(node_id, "done.on must be YYYY-MM-DD (or YYYY-MM for a migrated record)")
            if not done.get("evidence"):
                err(node_id, "done.evidence is required: where the result can be checked")
    elif done is not None:
        err(node_id, "has a done record but its status is not done")
    if status == "dropped":
        if not isinstance(dropped, dict) or set(dropped) - {"on", "reason", "replaced_by"}:
            err(node_id, 'a dropped node needs "dropped": {"on": date, "reason": text, optional "replaced_by": id}')
        else:
            if not valid_day(dropped.get("on", "")):
                err(node_id, "dropped.on must be YYYY-MM-DD")
            if not dropped.get("reason"):
                err(node_id, "dropped.reason is required")
    elif dropped is not None:
        err(node_id, "has a dropped record but its status is not dropped")
    if kind == "ask" and status == "active" and not node.get("sent_on"):
        err(node_id, "an active ask records sent_on, the date it was sent")


def _check_recurring(node: dict, err) -> None:
    node_id = node["id"]
    every = node.get("every")
    if every is not None and recurrence.parse(every) is None:
        err(node_id, f"every {every!r} must be a count and a unit: 1d, 2w, 1m, 3m, 1y (days, weeks, months, years)")
    lead = node.get("lead")
    if lead is not None:
        days = recurrence.parse_lead(lead)
        if days is None:
            err(node_id, f"lead {lead!r} must be days or weeks, such as 3d or 1w")
        elif recurrence.parse(every) is not None and days >= recurrence.shortest_period(every):
            err(node_id, f"lead {lead} must be shorter than one period ({recurrence.describe(every)}), "
                         f"or every occurrence would open before the last one is due")
    last = node.get("last_done")
    if last is None:
        return
    if not isinstance(last, dict) or set(last) - {"on", "due", "evidence"}:
        err(node_id, 'last_done is {"on": date, "due": the date that occurrence was due, "evidence": text}')
        return
    if not valid_day(last.get("on", "")):
        err(node_id, "last_done.on must be YYYY-MM-DD")
    if "due" in last and not valid_day(last["due"]):
        err(node_id, "last_done.due must be YYYY-MM-DD")
    if not last.get("evidence"):
        err(node_id, "last_done.evidence is required: where that occurrence's result can be checked")


def _check_decision(node: dict, err) -> None:
    node_id = node["id"]
    options = node.get("options")
    keys = []
    if options is not None:
        if not isinstance(options, list):
            err(node_id, "options must be a list")
            options = []
        for option in options:
            if not isinstance(option, dict) or not KEY_RE.match(str(option.get("key", ""))) or not option.get("label"):
                err(node_id, "each option needs a kebab-case key and a label")
                continue
            if set(option) - {"key", "label", "note"}:
                err(node_id, f"option {option['key']} has unknown fields")
            keys.append(option["key"])
        if len(set(keys)) != len(keys):
            err(node_id, "option keys repeat")
    status = node.get("status")
    chosen, answer = node.get("chosen"), node.get("answer")
    if node.get("recommendation") is not None and node["recommendation"] not in keys:
        err(node_id, "recommendation must be one of the option keys")
    if status == "decided":
        if keys and chosen is not None and chosen not in keys:
            err(node_id, "chosen must be one of the decision's option keys")
        if keys and chosen is None and not answer:
            err(node_id, "a decided decision with options records chosen, one of its option keys, "
                         "or, decided as none of them, its answer")
        if not keys and not answer:
            err(node_id, "a decided decision without options records its answer")
        if not node.get("decided_on"):
            err(node_id, "a decided decision records decided_on")
    else:
        for key in ("chosen", "answer", "decided_on"):
            if node.get(key) is not None:
                err(node_id, f"{key} is set but the decision is not decided")


def _anchors(path: Path, cache: dict) -> set[str]:
    if path not in cache:
        slugs: set[str] = set()
        counts: dict[str, int] = {}
        in_code = False
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lstrip().startswith("```"):
                in_code = not in_code
            if in_code:
                continue
            match = re.match(r"^#{1,6}\s+(.*?)\s*#*\s*$", line)
            if not match:
                continue
            text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", match.group(1))
            text = text.replace("`", "").replace("*", "")
            slug = re.sub(r"[^\w\- ]", "", text.lower()).replace(" ", "-")
            n = counts.get(slug, 0)
            counts[slug] = n + 1
            slugs.add(slug if n == 0 else f"{slug}-{n}")
        cache[path] = slugs
    return cache[path]


def _check_paths(roadmap: Roadmap, node: dict, warn) -> None:
    node_id = node["id"]
    cache = roadmap.__dict__.setdefault("_anchor_cache", {})
    paths = list(node.get("refs") or [])
    if isinstance(node.get("project"), str):
        paths.append(node["project"])
    for ref in paths:
        target, _, anchor = ref.partition("#")
        path = roadmap.refs_root / target
        if not path.exists():
            warn(node_id, f"reference {ref} does not exist (paths are relative to {roadmap.refs_root.as_posix()}/)")
        elif anchor and path.suffix == ".md" and anchor not in _anchors(path, cache):
            warn(node_id, f"reference {ref}: no heading with that anchor")


# --------------------------------------------------------------------------- the whole graph

def _check_consistency(roadmap: Roadmap, today: date, err, warn) -> None:
    infos = graph.compute(roadmap, today)
    resolver = getattr(roadmap, "resolver", None)
    for node_id in sorted(roadmap.nodes, key=natural_key):
        node = roadmap.nodes[node_id]
        status = node.get("status")
        local = [n for n in node.get("needs") or [] if not is_external(n)]
        unmet = [n for n in local if infos[n].state not in graph.SATISFIED]
        _check_links(roadmap, node, status, warn)
        if status == "done":
            if unmet:
                err(node_id, "is done but still needs " + ", ".join(unmet) + " (finish or drop those, or remove the need)")
            for cond in node.get("when") or []:
                decision = roadmap.nodes[cond["decision"]]
                if decision.get("status") == "decided" and decision.get("chosen") not in cond["is"]:
                    err(node_id, f"is done on a branch {decision['id']} did not choose")
        if status == "active" and unmet:
            warn(node_id, "is active while it still needs " + ", ".join(unmet))
        state = infos[node_id].state
        kind = node.get("kind")
        if state in NEEDS_DONE_WHEN.get(kind, ()) and not node.get("done_when"):
            what = f"{state} work" if kind == "work" else f"a {state} recurring item"
            finish = "what finished means" if kind == "work" else "what finishes one occurrence"
            warn(node_id, f"is {what} with no done_when: say {finish}, so whoever picks it up knows "
                          f"when to stop (`roadmap set {node_id} done_when=\"...\"`)")
        for target in infos[node_id].dead:
            warn(node_id, f"stranded: needs {target}, which will never happen "
                          f"({graph.why_dead(roadmap.nodes, target, resolver)}); " + graph.RECONCILE)
        replacement = (node.get("dropped") or {}).get("replaced_by") if status == "dropped" else None
        if isinstance(replacement, str) and replacement in infos and infos[replacement].state in graph.DEAD:
            warn(node_id, f"dropped.replaced_by names {replacement}, which will never happen either")


def _check_links(roadmap: Roadmap, node: dict, status, warn) -> None:
    """Warnings, never errors, for needs on other roadmaps: another roadmap's problems never block an edit here."""
    node_id = node["id"]
    for ref in (n for n in node.get("needs") or [] if is_external(n)):
        match = EXTERNAL_RE.match(ref)
        if not match:
            continue  # a malformed reference is an error in _check_node
        if roadmap.name and match.group(1) == roadmap.name:
            warn(node_id, f"needs {ref}, which names this roadmap itself: write {match.group(2)}")
            continue
        found = graph.external(roadmap, ref)
        if ref in getattr(roadmap.resolver, "loops", ()):
            warn(node_id, f"needs {ref}, which through other roadmaps needs it back: a loop, so nothing in it can "
                          f"finish; remove one of the links")
        elif found.state is None:
            warn(node_id, f"needs {ref}, which cannot be resolved: {found.problem}; it waits until it can be")
        elif found.kind == "recurring":
            warn(node_id, f"needs {ref}, a recurring item in another roadmap: it never finishes, so this will wait forever")
        elif status == "done" and found.state not in graph.SATISFIED:
            warn(node_id, f"is done but needs {ref}, which is {found.state} in its own roadmap")


def _check_notes(roadmap: Roadmap, err, override: set[str] | None = None) -> None:
    notes = roadmap.base / NOTES_DIR
    if override is not None:
        rels = sorted(override)
    elif notes.is_dir():
        rels = sorted(p.relative_to(notes).as_posix() for p in notes.rglob("*") if p.is_file())
    else:
        return
    for rel in rels:
        if not rel.endswith(".md"):
            err(f"{NOTES_DIR}/{rel}", "notes are Markdown files")
            continue
        parts = rel.split("/")
        stem = parts[-1][:-3]
        if rel == "roadmap.md":
            continue
        if len(parts) == 1 and stem in roadmap.nodes:
            continue
        if len(parts) == 2 and parts[0] == "families" and stem in roadmap.families:
            continue
        if len(parts) == 2 and parts[0] == "lanes" and stem in roadmap.lane_keys:
            continue
        err(f"{NOTES_DIR}/{rel}", "does not belong to a node, family or lane (notes/<ID>.md, notes/families/<key>.md, notes/lanes/<key>.md, notes/roadmap.md)")


def notes_size_message(roadmap: Roadmap, rel: str, size: int) -> str:
    """The warning for a notes file over NOTES_LIMIT, naming where its records belong."""
    stem = rel.split("/")[-1][:-3]
    project = (roadmap.nodes.get(stem) or {}).get("project") if "/" not in rel else None
    home = f"the owning project ({project})" if isinstance(project, str) else "the owning project"
    return (f"notes/{rel} is {size:,} characters, over the {NOTES_LIMIT:,} limit: condense it to the current state, "
            f"decisions and constraints, and move dated run records, receipts, measurements and logs to {home}, "
            f"linking them from here")


def _check_notes_size(roadmap: Roadmap, warn, override: set[str] | None = None,
                      texts: dict[str, str] | None = None) -> None:
    """A warning for each notes file over NOTES_LIMIT: every read of its node prints it whole."""
    notes = roadmap.base / NOTES_DIR
    texts = texts or {}
    if override is not None:
        rels = sorted(override)
    elif notes.is_dir():
        rels = sorted(p.relative_to(notes).as_posix() for p in notes.rglob("*.md") if p.is_file())
    else:
        return
    for rel in rels:
        if not rel.endswith(".md"):
            continue
        if rel in texts:
            size = len(texts[rel])
        else:
            path = notes / rel
            if not path.is_file():
                continue
            size = len(path.read_text(encoding="utf-8", errors="replace"))
        if size > NOTES_LIMIT:
            parts = rel.split("/")
            where = parts[0][:-3] if len(parts) == 1 and parts[0][:-3] in roadmap.nodes else f"notes/{rel}"
            warn(where, notes_size_message(roadmap, rel, size))


def _check_usage(roadmap: Roadmap, warn) -> None:
    used_families = {f for n in roadmap.nodes.values() for f in n.get("families") or []}
    used_tags = {t for n in roadmap.nodes.values() for t in n.get("tags") or []}
    used_lanes = {n.get("lane") for n in roadmap.nodes.values()}
    for key in roadmap.families:
        if key not in used_families:
            warn("registry", f"family {key} has no nodes")
    for key in roadmap.tags:
        if key not in used_tags:
            warn("registry", f"tag {key} has no nodes")
    for key in roadmap.lane_keys:
        if key not in used_lanes:
            warn("registry", f"lane {key} has no nodes")


def formatting_issues(roadmap: Roadmap) -> list[Issue]:
    """Node files not in canonical form; `fmt` rewrites them."""
    return [Issue("error", node_id, "not in canonical form: run `roadmap fmt`")
            for node_id, text in sorted(roadmap.raw.items(), key=lambda kv: natural_key(kv[0]))
            if text != dump(roadmap.nodes[node_id])]
