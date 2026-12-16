# Graph model, states and ranking

Code: `model.py` (schema), `graph.py` (states, dead routes, ranking), `check.py` (rules).

## Nodes

- Kinds: `work`, `ask` (someone else acts), `decision` (options or a free answer), `milestone` (done when its needs are), `recurring` (repeats, never finishes; [recurring.md](recurring.md)).
- A decided decision with options records `chosen`, one of its keys, or no `chosen` and an `answer` when the decider took none of them (`decide --other`); the answer is then the decision, and every branch that waits on one of its options is not taken.
- Stored lifecycle: work and asks `planned`, `active`, `done`, `dropped`; decisions `open`, `decided`, `dropped`; milestones and recurring items no status, or `dropped`.
- Edges point from a node to what it waits on: its `needs` (local ids, or `<roadmap>:<ID>` in another roadmap, [links.md](links.md)) and the decisions its `when` conditions name.
- `model.KIND_FIELDS`, `REQUIRED`, `STRING_FIELDS`, `DATE_FIELDS` are the schema; `check._check_node` enforces it.

## Computed states

`graph.Evaluator` computes a node's state on demand and memoizes it; `compute` evaluates every node.
Evaluation order for one node:

1. `dropped` status: dropped.
2. A `when` decision decided another way (or as none of its options), or dropped: not-taken (unless the node is already done).
3. Decided decision: decided; done work or ask: done.
4. Needs: an unmet need is one whose state is not satisfied (`done`, `decided`, `not-taken`, `dropped`); a dead need (dropped or not taken) that nothing covers makes the node stranded.
5. A milestone with no unmet need and no pending decision: done.
6. A pending `when` decision: pending-decision; unmet needs: waiting when every one is an ask, a decision or another roadmap's node, else blocked.
7. A decision: open.
8. A future `not_before`: scheduled; a recurring item before its window: scheduled, inside or past it: due.
9. Otherwise active (status active) or ready.

A dead need is covered, so the dependent is not stranded, when the dependent also needs a live node on another branch of the same decision, or needs the decision itself (a conditional need), or the dead need was dropped with `replaced_by` and the dependent needs the replacement.
`option_effects` replays each option of an open decision to say which live nodes it would close and which it would strand.

## Ranking

- `priority` P1 to P4, omitted is P2.
- `ranking` gives every live node an effective priority: the highest of its own and of every live node that waits on it, directly or transitively, with `via` naming the source; `unblocks` counts those waiting nodes.
- `rank_key` orders startable work by effective priority, then most unblocked, then earliest `due`; views break remaining ties by lane order, dependency depth and id.
- Recurring items unblock nothing, so views list due ones separately instead of ranking them among work.
- Priority is advisory: no state depends on it, and the owner alone sets P1 (a rule the guide and skill state; the tool cannot tell who runs it).

## Rules that keep the graph meaningful

- Ids are capital letters and digits, and the prefix must be registered for the node's kind.
- No dependency cycles (an error); a stranded node is a warning that says how to reconcile it.
- A done node cannot still need an unmet local node.
- Nothing may need a recurring item.
- Ready, active or scheduled work, and any live recurring item, without `done_when` is a warning.
- A notes file over 8,000 characters is a warning; notes hold current state and decisions, and logs belong in the owning project.
