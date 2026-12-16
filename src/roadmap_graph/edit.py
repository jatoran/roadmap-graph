"""Safe edits. Each command changes a working copy, verifies the whole graph, then writes and re-renders.

An edit that would add a verifier error writes nothing. Errors that already existed before the
edit do not block it, so a broken roadmap can be repaired one edit at a time. Every node an edit
changes gets `updated_on` set to the edit's date in the roadmap's time zone, unless the edit sets `updated_on` itself
(backdating) or only rewrites ids (`rename`); the edit then prints the verifier's warnings about
those nodes, so whoever touches a node sees what it still lacks.
"""
from __future__ import annotations

import copy
import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import check as checker
from . import graph, recurrence, render
from .model import (DEFAULT_PRIORITY, ID_RE, KEY_RE, LIST_FIELDS, REQUIRED, Roadmap, canonical, dump,
                    natural_key, save_node, save_registry, valid_day, write_text_atomic)

SETTABLE = {"title", "summary", "next", "done_when", "lane", "owner", "who", "project", "commitment", "priority",
            "not_before", "due", "every", "lead", "question", "recommendation", "revisit", "decided_by", "decided_on",
            "sent_on", "kind", "created_on", "updated_on"}
# Fields inside a node's records that `set` may correct, such as a backdated completion.
RECORD_FIELDS = {"done.on", "done.evidence", "dropped.on", "dropped.reason",
                 "last_done.on", "last_done.due", "last_done.evidence"}
# A roadmap's own settings in registry.json, set by `configure`.
SETTINGS = ("title", "timezone", "refs_root")
RECORD_MAKERS = {"done": "`done` records one", "dropped": "`drop` records one",
                 "last_done": "`done` records an occurrence"}


class EditError(Exception):
    """A refused edit; the message says why and nothing was written."""


@dataclass
class Result:
    messages: list[str] = field(default_factory=list)
    written: list[str] = field(default_factory=list)


class Session:
    def __init__(self, roadmap: Roadmap, today: date):
        self.rm = roadmap
        self.today = today
        self.nodes = copy.deepcopy(roadmap.nodes)
        self.registry = copy.deepcopy(roadmap.registry)
        self.changed: set[str] = set()
        self.mechanical: set[str] = set()       # changed only by an id rewrite: keeps its updated_on
        self.explicit_updated: set[str] = set()  # the edit sets updated_on itself
        self.added: set[str] = set()
        self.renamed: dict[str, str] = {}
        self.note_writes: dict[Path, str] = {}
        self.note_moves: list[tuple[Path, Path]] = []
        self.registry_changed = False

    # ----------------------------------------------------------------- access
    def get(self, node_id: str) -> dict:
        if node_id not in self.nodes:
            raise EditError(f"no node {node_id}")
        return self.nodes[node_id]

    def touch(self, node_id: str) -> dict:
        node = self.get(node_id)
        self.changed.add(node_id)
        self.mechanical.discard(node_id)
        return node

    # ----------------------------------------------------------------- commit
    def _stamp(self) -> None:
        """Every node this edit really changed was updated today, unless the edit gave the date itself."""
        for node_id in self.changed - self.mechanical - self.explicit_updated:
            if node_id in self.nodes:
                self.nodes[node_id]["updated_on"] = self.today.isoformat()

    def commit(self) -> Result:
        self._stamp()
        trial = Roadmap(base=self.rm.base, registry=self.registry, nodes=self.nodes, raw={}, files={},
                        problems=list(self.rm.problems), name=self.rm.name, resolver=self.rm.resolver)
        for node_id, node in self.nodes.items():
            if node_id in self.changed or node_id not in self.rm.raw:
                trial.raw[node_id] = dump(node)
            else:
                trial.raw[node_id] = self.rm.raw[node_id]
            trial.files[node_id] = trial.node_path(node_id)
        before = {(i.where, i.message) for i in checker.check(self.rm, self.today, views=False) if i.level == "error"}
        notes_text = {self.rm.notes_rel(path): text for path, text in self.note_writes.items()}
        issues = checker.check(trial, self.today, views=False, notes_override=self._notes_after(), notes_text=notes_text)
        after = [i for i in issues if i.level == "error"]
        new = [i for i in after if (i.where, i.message) not in before]
        if new:
            raise EditError("refused, nothing written:\n" + "\n".join(i.line() for i in new))
        result = Result()
        result.messages += self._newly_stranded(trial)
        result.messages += self._touched_warnings(issues, notes_text)
        if self.registry_changed:
            self.rm.registry = self.registry
            save_registry(self.rm)
            result.written.append("registry.json")
        for old, new_id in self.renamed.items():
            old_path = self.rm.node_path(old)
            if old_path.exists():
                trash = self.rm.base / ".trash" / f"{old}.renamed-to-{new_id}.json"
                trash.parent.mkdir(parents=True, exist_ok=True)
                os.replace(old_path, trash)
                result.written.append(f"nodes/{old}.json -> .trash/{trash.name}")
            self.rm.nodes.pop(old, None)
            self.rm.raw.pop(old, None)
            self.rm.files.pop(old, None)
        for node_id in sorted(self.changed, key=natural_key):
            save_node(self.rm, self.nodes[node_id])
            result.written.append(f"nodes/{node_id}.json")
        for src, dst in self.note_moves:
            os.replace(src, dst)
            result.written.append(f"{self.rm.rel(src)} -> {self.rm.rel(dst)}")
        for path, text in self.note_writes.items():
            write_text_atomic(path, text)
            result.written.append(self.rm.rel(path))
        if after:
            result.messages.append(f"views not rendered: {len(after)} error(s) that predate this edit remain; run `roadmap check`")
        else:
            result.written += render.write_views(self.rm, self.today)
        return result

    def _newly_stranded(self, trial: Roadmap) -> list[str]:
        """A line for each node this edit leaves stranded, so whoever made it reconciles them."""
        before = graph.compute(self.rm, self.today)
        after = graph.compute(trial, self.today)
        out = []
        for node_id in sorted(after, key=natural_key):
            info = after[node_id]
            if info.state != "stranded":
                continue
            fresh = [n for n in info.dead if node_id not in before or n not in before[node_id].dead]
            for need in fresh:
                out.append(f"STRANDED {node_id}: needs {need}, which will never happen "
                           f"({graph.why_dead(trial.nodes, need, trial.resolver)}); "
                           + graph.RECONCILE)
        if out:
            out.append("`roadmap dead` lists every stranded node and the routes that closed.")
        return out

    def _touched_warnings(self, issues: list[checker.Issue], notes_text: dict[str, str]) -> list[str]:
        """The verifier's warnings about what this edit touched: changed nodes and the notes files it wrote.
        Stranding is reported by `_newly_stranded`, so it is not repeated here."""
        touched = (self.changed - self.mechanical) | {f"notes/{rel}" for rel in notes_text}
        out = [i.line() for i in issues
               if i.level == "warning" and i.where in touched and not i.message.startswith("stranded:")]
        for node_id in sorted(self.added, key=natural_key):
            node = self.nodes.get(node_id) or {}
            if node.get("kind") in ("work", "recurring") and not node.get("done_when") and not any(
                    i.where == node_id and "done_when" in i.message for i in issues):
                out.append(f"NOTE    {node_id}: no done_when yet; set one before it can start "
                           f"(`roadmap set {node_id} done_when=\"...\"`) so whoever picks it up knows when it is finished")
        return out

    def _notes_after(self) -> set[str]:
        """Note files as they will exist after this edit, relative to notes/."""
        notes = self.rm.base / "notes"
        existing = {p.relative_to(notes).as_posix() for p in notes.rglob("*.md")} if notes.is_dir() else set()
        for src, dst in self.note_moves:
            existing.discard(src.relative_to(notes).as_posix())
            existing.add(dst.relative_to(notes).as_posix())
        for path in self.note_writes:
            existing.add(path.relative_to(notes).as_posix())
        return existing

    # ----------------------------------------------------------------- node edits
    def add(self, node: dict, blocks: list[str]) -> str:
        node_id = node["id"]
        if node_id in self.nodes:
            raise EditError(f"{node_id} already exists; choose another id or use `set`")
        if not ID_RE.match(node_id):
            raise EditError("id must be capital letters followed by digits")
        node = {k: v for k, v in node.items() if v not in (None, [], "")}
        node.setdefault("created_on", self.today.isoformat())  # backdated with --created-on
        if node.get("priority") == DEFAULT_PRIORITY:
            node.pop("priority")
        self.nodes[node_id] = canonical(node)
        self.changed.add(node_id)
        self.added.add(node_id)
        for target in blocks:
            other = self.touch(target)
            other["needs"] = sorted(set(other.get("needs") or []) | {node_id}, key=natural_key)
        return node_id

    def set_fields(self, node_id: str, assignments: dict[str, str]) -> None:
        node = self.touch(node_id)
        for key, value in assignments.items():
            if key == "status":
                raise EditError("change status with start, done, drop, reopen or decide, which keep its records")
            if key in RECORD_FIELDS:
                record, part = key.split(".", 1)
                if not isinstance(node.get(record), dict):
                    raise EditError(f"{node_id} has no {record} record; {RECORD_MAKERS[record]}")
                if not value:
                    raise EditError(f"{key} cannot be cleared; `reopen` removes the whole record")
                node[record][part] = value
                continue
            if key not in SETTABLE:
                raise EditError(f"{key} cannot be set this way; settable: {', '.join(sorted(SETTABLE | RECORD_FIELDS))}")
            if value == "":
                if key in REQUIRED.get(node.get("kind"), ()):
                    raise EditError(f"{key} is required and cannot be removed")
                node.pop(key, None)
            else:
                node[key] = value
            if key == "updated_on":
                self.explicit_updated.add(node_id)
        if node.get("commitment") == "committed":
            node.pop("commitment")
        if node.get("priority") == DEFAULT_PRIORITY:
            node.pop("priority")

    def adjust_list(self, node_id: str, key: str, add: list[str], remove: list[str]) -> None:
        if key not in LIST_FIELDS:
            raise EditError(f"{key} is not a list field")
        node = self.touch(node_id)
        values = list(node.get(key) or [])
        for value in remove:
            if value not in values:
                raise EditError(f"{node_id} {key} has no {value}")
            values.remove(value)
        for value in add:
            if value not in values:
                values.append(value)
        if values:
            node[key] = values
        else:
            node.pop(key, None)

    def set_when(self, node_id: str, add: dict[str, list[str]], remove: list[str], clear: bool) -> None:
        node = self.touch(node_id)
        when = [] if clear else [c for c in node.get("when") or [] if c.get("decision") not in remove]
        for decision, options in add.items():
            when = [c for c in when if c.get("decision") != decision] + [{"decision": decision, "is": options}]
        if when:
            node["when"] = when
        else:
            node.pop("when", None)

    def start(self, node_id: str, on: str) -> None:
        node = self.touch(node_id)
        if node.get("kind") not in ("work", "ask") or node.get("status") != "planned":
            raise EditError(f"{node_id} is a {node.get('kind')} with status {node.get('status')}; start applies to planned work and asks")
        node["status"] = "active"
        if node["kind"] == "ask":
            node["sent_on"] = on

    def done(self, node_id: str, evidence: str, on: str, early: bool = False) -> str:
        """Finish work or an ask, or complete one occurrence of a recurring item; returns what happened."""
        node = self.touch(node_id)
        if not evidence:
            raise EditError("--evidence is required: where the result can be checked")
        if node.get("kind") == "recurring":
            return self._occurrence_done(node, evidence, on, early)
        if node.get("kind") not in ("work", "ask"):
            raise EditError(f"{node_id} is a {node.get('kind')}: decisions use decide, milestones finish when their needs do")
        node["status"] = "done"
        node["done"] = {"on": on, "evidence": evidence}
        return f"{node_id} is done"

    def _occurrence_done(self, node: dict, evidence: str, on: str, early: bool) -> str:
        """Record one occurrence of a recurring item and move `due` to the next one (recurrence.next_due).

        Only an open occurrence (state due) can be completed, so a repeated `done` never skips one; `early`
        completes a scheduled occurrence before its window opens."""
        node_id = node["id"]
        info = graph.compute(graph.scratch(self.rm, self.nodes), self.today)[node_id]
        if info.state == "dropped":
            raise EditError(f"{node_id} is dropped; `reopen` it first")
        if info.state == "scheduled" and not early:
            raise EditError(f"{node_id} is scheduled ({info.reason}): nothing is due yet. Pass --early to record "
                            f"this occurrence ahead of its window, or `set {node_id} due=YYYY-MM-DD` to move it")
        if info.state not in ("due", "scheduled"):
            waits = "; ".join(part for part in (
                "stranded by " + ", ".join(info.dead) if info.dead else "",
                "decision " + ", ".join(info.pending) if info.pending else "",
                "needs " + ", ".join(info.unmet) if info.unmet else "") if part)
            raise EditError(f"{node_id} is {info.state}" + (f" ({waits})" if waits else "")
                            + ": an occurrence can be recorded once nothing it needs is open")
        due, every = node.get("due"), node.get("every")
        if not valid_day(due) or recurrence.parse(every) is None:
            raise EditError(f"{node_id} needs a valid due date and every before an occurrence can be recorded")
        if not valid_day(on):
            raise EditError(f"--on {on!r} must be a date, YYYY-MM-DD")
        nxt = recurrence.next_due(date.fromisoformat(due), every, date.fromisoformat(on)).isoformat()
        node["last_done"] = {"on": on, "due": due, "evidence": evidence}
        node["due"] = nxt
        return f"{node_id}: the occurrence due {due} is done; the next is due {nxt}"

    def drop(self, node_id: str, reason: str, on: str, replaced_by: str | None = None) -> list[str]:
        """Drop a node. With a replacement, every live node that needs it needs the replacement
        instead, with a dated note saying why; returns the rewired ids."""
        node = self.touch(node_id)
        if not reason:
            raise EditError("--reason is required")
        if replaced_by is not None:
            if replaced_by == node_id or replaced_by not in self.nodes:
                raise EditError(f"--replaced-by must name another existing node, not {replaced_by}")
            states = graph.compute(graph.scratch(self.rm, self.nodes), self.today)
            if states[replaced_by].state in graph.DEAD:
                raise EditError(f"{replaced_by} will never happen either ({states[replaced_by].state})")
        node["status"] = "dropped"
        node["dropped"] = {"on": on, "reason": reason}
        if replaced_by is not None:
            node["dropped"]["replaced_by"] = replaced_by
        node.pop("done", None)
        if replaced_by is None:
            return []
        rewired = []
        states = graph.compute(graph.scratch(self.rm, self.nodes), self.today)
        for other_id, other in self.nodes.items():
            if other_id == node_id or node_id not in (other.get("needs") or []) or states[other_id].state not in graph.LIVE:
                continue
            self.touch(other_id)
            needs = [replaced_by if n == node_id else n for n in other["needs"]]
            other["needs"] = sorted(dict.fromkeys(needs), key=natural_key)
            self.note(self.rm.notes_path(other_id), f"{other_id}: {other.get('title')}",
                      f"needs {node_id} became {replaced_by}: {node_id} was dropped ({reason})", on)
            rewired.append(other_id)
        return sorted(rewired, key=natural_key)

    def reopen(self, node_id: str) -> str:
        """Undo a node's closing record; for a live recurring item, undo its last recorded occurrence."""
        node = self.touch(node_id)
        if node.get("kind") == "recurring" and node.get("status") != "dropped":
            last = node.get("last_done")
            if not isinstance(last, dict) or not last.get("due"):
                raise EditError(f"{node_id} is live and has no recorded occurrence to undo; "
                                f"`set {node_id} due=YYYY-MM-DD` moves its next due date")
            node["due"] = last["due"]
            node.pop("last_done")
            return (f"{node_id}: the occurrence done {last.get('on')} is undone; due {last['due']} again "
                    f"(the completion before it is not on record)")
        node.pop("done", None)
        node.pop("dropped", None)
        if node.get("kind") in ("milestone", "recurring"):
            node.pop("status", None)
        elif node.get("kind") == "decision":
            node["status"] = "open"
            for key in ("chosen", "answer", "decided_on"):
                node.pop(key, None)
        else:
            node["status"] = "planned"
            node.pop("sent_on", None)
        return f"{node_id} reopened"

    def decide(self, node_id: str, chosen: str | None, answer: str | None, by: str | None, on: str,
               other: bool = False) -> None:
        """Record a decision, replacing an earlier choice and answer (`decided_by`, who decides, stays unless `by`
        names someone): one of its options, with the decider's words as the answer if any, or with `other` none of
        them, the answer saying what was decided instead. Decided as none of its options, it closes every branch
        that waits on one of them."""
        node = self.touch(node_id)
        if node.get("kind") != "decision":
            raise EditError(f"{node_id} is not a decision")
        keys = [o["key"] for o in node.get("options") or []]
        if other:
            if chosen:
                raise EditError("give an option or --other, not both")
            if not keys:
                raise EditError(f"{node_id} has no options; give --answer alone")
            if not answer:
                raise EditError("--other needs --answer: what was decided instead of the options")
        elif keys and chosen not in keys:
            raise EditError(f"choose one of: {', '.join(keys)}, or --other with --answer when none of them is the answer")
        if not keys and not answer:
            raise EditError(f"{node_id} has no options; give --answer")
        for key in ("chosen", "answer"):
            node.pop(key, None)
        node["status"] = "decided"
        if chosen:
            node["chosen"] = chosen
        if answer:
            node["answer"] = answer
        node["decided_on"] = on
        if by:
            node["decided_by"] = by

    def options(self, node_id: str, add: dict[str, str], remove: list[str]) -> None:
        node = self.touch(node_id)
        if node.get("kind") != "decision":
            raise EditError(f"{node_id} is not a decision")
        options = [o for o in node.get("options") or [] if o.get("key") not in remove]
        for key, label in add.items():
            if not KEY_RE.match(key):
                raise EditError(f"option key {key!r} must be kebab-case")
            options = [o for o in options if o["key"] != key] + [{"key": key, "label": label}]
        if options:
            node["options"] = options
        else:
            node.pop("options", None)

    def rename(self, old: str, new: str) -> list[str]:
        node = self.get(old)
        if new in self.nodes:
            raise EditError(f"{new} already exists")
        if not ID_RE.match(new):
            raise EditError("id must be capital letters followed by digits")
        renamed = copy.deepcopy(node)
        renamed["id"] = new
        del self.nodes[old]
        self.changed.discard(old)
        self.nodes[new] = renamed
        self.changed.add(new)
        self.mechanical.add(new)  # an id rewrite is not an edit of what the node says: dates stay
        self.renamed[old] = new
        touched = []
        for node_id, other in self.nodes.items():
            hit = False
            if old in (other.get("needs") or []):
                other["needs"] = [new if n == old else n for n in other["needs"]]
                hit = True
            for cond in other.get("when") or []:
                if cond.get("decision") == old:
                    cond["decision"] = new
                    hit = True
            if hit:
                if node_id not in self.changed:
                    self.mechanical.add(node_id)
                self.changed.add(node_id)
                touched.append(node_id)
        old_notes, new_notes = self.rm.notes_path(old), self.rm.notes_path(new)
        if old_notes.exists():
            self.note_moves.append((old_notes, new_notes))
        return sorted(touched, key=natural_key)

    # ----------------------------------------------------------------- notes and registry
    def note(self, path: Path, heading: str, text: str, on: str) -> None:
        current = self.note_writes.get(path)
        if current is None:
            current = path.read_text(encoding="utf-8") if path.exists() else f"# {heading}\n\n"
        if not current.endswith("\n"):
            current += "\n"
        self.note_writes[path] = current + f"- {on}: {text}\n"

    def configure(self, assignments: dict[str, str]) -> None:
        """Set or clear the roadmap's settings: title, timezone, refs_root (`check` validates them)."""
        for key, value in assignments.items():
            if key not in SETTINGS:
                raise EditError(f"{key} is not a setting; settings: {', '.join(SETTINGS)}")
            if value:
                self.registry[key] = value
            else:
                self.registry.pop(key, None)
        self.registry_changed = True

    def define(self, section: str, key: str, title: str | None, summary: str, after: str | None) -> None:
        if section == "prefix":
            if not key.isupper() or not key.isalpha():
                raise EditError("a prefix is capital letters")
        elif not KEY_RE.match(key):
            raise EditError(f"{section} key must be kebab-case")
        if section == "lane":
            lanes = self.registry.setdefault("lanes", [])
            if any(l["key"] == key for l in lanes):
                raise EditError(f"lane {key} exists")
            entry = {"key": key, "title": title or key, "summary": summary}
            index = len(lanes)
            if after:
                positions = [i for i, l in enumerate(lanes) if l["key"] == after]
                if not positions:
                    raise EditError(f"no lane {after}")
                index = positions[0] + 1
            lanes.insert(index, entry)
        elif section == "family":
            self.registry.setdefault("families", {})[key] = {"title": title or key, "summary": summary}
        elif section in ("tag", "party"):
            self.registry.setdefault(section + "s" if section == "tag" else "parties", {})[key] = summary
        elif section == "prefix":
            kinds = [k.strip() for k in (title or "").split(",") if k.strip()]
            self.registry.setdefault("prefixes", {})[key] = {"title": summary, "kinds": kinds}
        else:
            raise EditError(f"unknown section {section}")
        self.registry_changed = True


def parse_assignments(items: list[str]) -> dict[str, str]:
    out = {}
    for item in items:
        if "=" not in item:
            raise EditError(f"expected field=value, got {item!r}")
        key, value = item.split("=", 1)
        out[key.strip()] = value
    return out


def parse_when(items: list[str]) -> dict[str, list[str]]:
    out = {}
    for item in items:
        if "=" not in item:
            raise EditError(f"expected DECISION=option[,option], got {item!r}")
        decision, options = item.split("=", 1)
        values = [o.strip() for o in options.replace("|", ",").split(",") if o.strip()]
        if not values:
            raise EditError(f"{item!r} names no option")
        out[decision.strip()] = values
    return out


def parse_options(items: list[str]) -> dict[str, str]:
    out = {}
    for item in items:
        if "=" not in item:
            raise EditError(f"expected key=Label, got {item!r}")
        key, label = item.split("=", 1)
        out[key.strip()] = label.strip()
    return out
