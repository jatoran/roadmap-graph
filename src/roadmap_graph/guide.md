# Roadmap guide

A roadmap is a typed dependency graph kept as files: one JSON file per node, a registry, optional notes, and generated views.
Agents read and change it through the `roadmap` command, which computes every state from the graph and verifies every edit against the whole graph before writing anything.
People read the generated `views/roadmap.html`.
Never plan in prose beside it: change the nodes, and the views regenerate.

## When a roadmap fits

- Use one for a project or program with parallel lanes, real dependencies, decisions that open or close branches, or steps that wait on other people.
- Use it for recurring upkeep someone has to be reminded of (`recurring` nodes), alongside that work.
- Do not use one for a flat to-do list, for the internal steps of a process another system already runs (a pipeline, a publishing schedule, a job queue), or for anything a machine runs on a schedule.
- Nodes point at the systems that do the work (`project`, `refs`); those systems keep their own status, and the roadmap never copies it.

## Finding a roadmap

- `roadmap` acts on `--at <name or folder>`, else `ROADMAP_DIR`, else the nearest roadmap at or above the working folder (a folder holding `registry.json` and `nodes/`, or such a folder named `roadmap` inside it).
- `roadmap catalog` lists every registered roadmap with live counts; `roadmap --at <name> overview` reads any of them from anywhere.
- `roadmap portfolio` shows what is in progress, due and next in every active roadmap.

## Reading it, from coarse to fine

| Need | Command | Size |
|---|---|---|
| The whole picture | `roadmap` (same as `overview`) | one screen: lanes, counts, what settled in the last 7 days, the eight things to start first (ranked), recurring items due, open decisions, open asks |
| Everything, one line each, without running anything | read `views/INDEX.md` | one line per node, the ranked next fifteen first |
| One lane | `roadmap lane <lane>` | that lane's open nodes; `--all` adds the closed ones |
| A family of related nodes across lanes | `roadmap family <family>` | the family's notes and its nodes |
| One node in full | `roadmap show <ID>` | every field, its needs and what it unlocks with their states, its notes |
| What must happen before a node | `roadmap path <ID>` | the tree of unmet needs |
| What waits on a node | `roadmap impact <ID>` | the tree of open dependents |
| What to do next | `roadmap ready` | work in progress, recurring items due now, then everything that can start now (work, decisions to make, asks to send), ranked |
| Open decisions | `roadmap decisions` | each question, its options, and what each option turns on, closes and would strand |
| Dead routes | `roadmap dead` | stranded nodes to reconcile, open decisions whose options would strand live work, branches decisions closed, dropped nodes |
| Asks to other people | `roadmap waiting --who <party>` | open asks by who must act, with what each unblocks |
| Filtered lists | `roadmap list --state blocked --lane <lane>` | also `--family`, `--tag`, `--kind`, `--owner`, `--who`, `--all` |
| Text search | `roadmap search "text"` | over fields and notes |
| What a state means | `roadmap states` | every computed state |

Start every session in a project with `roadmap`.
Its "Settled in the last 7 days" lists what closed since: decisions with the option chosen (or "none of the options") and the decider's words (`answer`), work and asks done with their evidence, nodes dropped with the reason, recurring occurrences recorded, newest first.
Answers often arrive from outside a session (the owner may answer through another tool that writes them here and commits them), so read that block before planning and act on each answer; when an answer's words contradict the option recorded, follow the words and raise it with the owner.

Add `--json` before the command for machine-readable output (each node then also carries `state`, `effective_priority`, `priority_from`, `unblocks`, `finished_on` and, for a recurring item, `window_opens`).
Add `--today YYYY-MM-DD` to evaluate states, and date edits, on another date.

The HTML view has three layouts of the same lanes: Board (rows are stages: Now, Next, Step 2 and on, with Done above), Flow (every item on the row of its longest chain of needs, decision branches drawn as dashed links), and List (a table); it opens in Flow with every link drawn.
Clicking an item opens its details; hovering traces what it needs and what it unlocks, fading the rest without hiding its links; search and filters dim what does not match instead of hiding it.

## Changing it

Prefer the commands: each changes a working copy, runs the whole verifier, and writes nothing if the change would add an error; on success it writes the node files in canonical form and regenerates the views.
Every node a command changes gets `updated_on` set to today, unless the command sets `updated_on` itself or only rewrites ids (`rename`).
A command then prints the verifier's warnings about the nodes it touched (a missing `done_when`, notes over the size limit, an unresolvable link), so whoever works on a node sees what it still lacks.

| Change | Command |
|---|---|
| Add a node | `roadmap add --prefix W --lane <lane> --title "..." --summary "..." [--needs W03] [--blocks W07] [--family f] [--tag t] [--next "..."] [--done-when "..."] [--priority P3] [--due YYYY-MM-DD] [--created-on YYYY-MM-DD]` |
| Insert a step before an existing node | `add ... --blocks W07`: the new node becomes one of W07's needs |
| Add an ask | `add --prefix A --lane <lane> --who <party> --title "..." --summary "..."` |
| Add a decision | `add --prefix Q --lane <lane> --title "..." --summary "..." --question "...?" --option yes="Yes" --option no="No" [--decided-by <party>]`; no options means a free answer |
| Add a milestone | `add --prefix M --lane <lane> --title "..." --summary "..." --needs W03,W05` |
| Add a recurring item | `add --prefix R --lane <lane> --title "..." --summary "..." --every 1w --due YYYY-MM-DD [--lead 3d] --done-when "..."` |
| Put a node on a branch | `--when Q04=api` on `add`, or `roadmap when W12 +Q04=api` |
| Edit scalar fields | `roadmap set W12 summary="..." next="..." priority=P3 due=2026-12-01` (an empty value clears an optional field) |
| Backdate or correct a date | `roadmap set W12 created_on=2026-09-01 updated_on=2026-09-15`, `set W11 done.on=2026-10-20` (also `done.evidence`, `dropped.on`, `dropped.reason`, `decided_on`, `sent_on`, `last_done.on`, `last_done.evidence`); `start`, `done`, `drop`, `decide` and `note` take `--on YYYY-MM-DD` |
| Edit lists | `roadmap needs W12 +W10 -A03`; likewise `tags`, `families`, `refs` |
| Start, finish, drop, reopen | `start W11` (an ask: marks it sent), `done W11 --evidence "where to check"`, `drop W19 --reason "..." [--replaced-by W20]`, `reopen W11` |
| Complete a recurring occurrence | `done R01 --evidence "where to check"` (moves `due` to the next occurrence; `--early` before its window opens); `reopen R01` undoes the last; `drop R01 --reason "..."` retires it |
| Record a decision | `roadmap decide Q04 api [--answer "the decider's words"] [--by <party>]`; a decision without options: `decide Q06 --answer "..."`; when the answer is none of the options: `decide Q04 --other --answer "what was decided instead"` (it closes every option's branch); deciding again replaces the choice and answer, and `reopen Q04` undoes it |
| Edit decision options | `roadmap option Q03 +hybrid="Both" -legacy` |
| Rename an id | `roadmap rename W17 W18` (rewrites every reference in this roadmap; documents elsewhere and other roadmaps' links still need a search) |
| Add a note | `roadmap note W12 "text"`, `note family:<key> "text"`, `note lane:<key> "text"`, `note roadmap "text"` |
| Add a lane, family, tag, party or prefix | `roadmap define lane ops --title "Operations" --summary "..."`, `define prefix HQ --title work --summary "server work"` |
| Change the settings | `roadmap configure title="..." timezone=Europe/London refs_root=..` |

Editing a node or notes file by hand is allowed; then set its `updated_on`, run `roadmap fmt` (canonical form) and `roadmap check`, and fix every error before committing.
`check` fails on any error, including views that are out of date (`roadmap render`); `check --strict` fails on warnings too.
Nodes are never deleted: drop them with a reason, so the decision stays on record.

## Node files

`nodes/<ID>.json`, one object in canonical key order.
Required: `id`, `kind`, `title`, `lane`, `summary`, `created_on`, `updated_on`; `status` for work, asks and decisions; `every` and `due` for a recurring item.

| Field | Meaning |
|---|---|
| `kind` | `work`; `ask` (someone else must act); `decision` (a choice with options, or a free answer); `milestone` (done when all its needs are); `recurring` (repeats on a cadence and never finishes) |
| `status` | work and asks: `planned`, `active`, `done`, `dropped`; decisions: `open`, `decided`, `dropped`; milestones and recurring items: none, or `dropped` |
| `title`, `summary` | what it is and what it delivers, lean: under 90 and 500 characters; depth goes in notes |
| `next`, `done_when` | the immediate next step; the acceptance condition (for a recurring item, what finishes one occurrence) |
| `needs` | ids that must be satisfied first (done or decided), or `<roadmap>:<ID>` for a node in another registered roadmap |
| `when` | `[{"decision": "Q04", "is": ["api"]}]`: the node exists only on that branch; undecided means waiting on the decision, another choice means not taken |
| `not_before` | a date the node cannot start before (scheduled until then) |
| `due` | optional: a date it should be finished by, shown and used as the last tie-break of the ranking, never a state; for a recurring item, required: when its next occurrence is due |
| `every`, `lead`, `last_done` | recurring items: the cadence (`1d`, `2w`, `1m`, `3m`, `1y`), how early each occurrence opens (`3d`, `1w`), and the last occurrence `{"on", "due", "evidence"}` |
| `commitment` | `proposed` or `exploratory`; omitted means committed |
| `priority` | optional: `P1` (first), `P3` or `P4` (later); omitted means `P2` |
| `owner`, `who`, `decided_by` | parties from the registry: who drives it, who an ask goes to, who makes a decision |
| `question`, `options`, `chosen`, `answer`, `recommendation`, `decided_on`, `revisit` | decision fields |
| `families`, `tags` | groupings from the registry |
| `project`, `refs` | the owning project and context documents, as paths relative to the roadmap's `refs_root`, with `#anchor` where useful; `check` warns when a path or heading anchor no longer exists |
| `done`, `dropped`, `sent_on` | `{"on", "evidence"}`, `{"on", "reason", "replaced_by"}` (`replaced_by` optional: the node that supersedes it), and when an active ask was sent |
| `created_on`, `updated_on` | when the node came into being and when its record last changed |

Dates are calendar dates, `YYYY-MM-DD`, in the roadmap's time zone.

## Computed states

A state is never stored: it follows from statuses, needs, branches, recurring windows and today's date.

| State | Meaning |
|---|---|
| `active` | work in progress, or an ask that has been sent |
| `ready` | can start now (an ask: can be sent now) |
| `due` | a recurring item whose next occurrence is open |
| `open` | a decision that can be made now |
| `stranded` | needs a node that will never happen and nothing covers it: reconcile it |
| `scheduled` | cannot start before a date: its `not_before`, or a recurring item's next window |
| `waiting` | every unmet need is someone else's: an ask, a decision, or a node in another roadmap |
| `pending-decision` | on a branch whose decision is still open |
| `blocked` | an unmet need is work or a milestone |
| `done`, `decided` | finished (a milestone: every need satisfied) |
| `not-taken` | on a branch its decision did not choose |
| `dropped` | will not be done, with a reason |

## Priority and ranking

- `priority` is optional: `P1` goes first, `P3` and `P4` later, and none means `P2`.
- Priority is inherited upstream: a node's effective priority is the highest among its own and every open node that waits on it, so `P1` on a goal raises everything on its path (`P1 via W40`).
- `unblocks` counts the open nodes that wait on a node, directly or through others.
- `ready`, the overview and INDEX.md rank by effective priority, then most unblocked, then earliest `due`, then lane order.
- `P1` is the owner's call: an agent may set `P2` to `P4`, and proposes a `P1` in a note (`roadmap note W12 "proposing P1: ..."`) for the owner to accept.
  Otherwise everything drifts to `P1` and the ranking stops meaning anything.

## Recurring items

- A `recurring` node is upkeep on a cadence: `every` is the cadence, `due` the date its next occurrence is due, and each occurrence opens `lead` before that date (default half a period, at most a week; a daily item opens on its day).
  Until then it is `scheduled`; from then, and past its date, it is `due`.
- `done R01 --evidence ...` records `last_done` and moves `due` forward by whole periods past both the old due date and the completion date, so missed occurrences never pile up.
  Only an open occurrence can be completed, so a repeated `done` never skips one; `--early` completes a scheduled one.
- Months step by calendar month, and a due date on a month's last day stays on the last day of each month.
- Nothing may need a recurring item, because it never finishes; it may need set-up work, and is blocked until that is done.
- Its history is not kept on the node: `last_done.evidence` points at where each occurrence's result lives.
- `ready`, the overview and the portfolio list due items in their own section, earliest due first.

## Finish conditions and notes

- Work that can be picked up now (ready, active or scheduled), or a live recurring item, without `done_when` is a `check` warning, and every edit of it repeats the warning.
- Notes are optional Markdown, read only when a node needs more context: `notes/<ID>.md`, `notes/families/<family>.md`, `notes/lanes/<lane>.md`, and `notes/roadmap.md` for roadmap-wide context.
- Notes hold what someone deciding or picking up the work needs: the current state, decisions and constraints, with dated lines for changes.
  Run logs, receipts, measurements and journals belong in the owning project, linked from the notes.
- A notes file over 8,000 characters is a `check` warning, repeated by `show` and every edit of its node until someone condenses it.

## Dead routes and stranded nodes

A node is dead when it is dropped, or on a branch its decision did not take; it stays on record, and `roadmap dead` lists every one.
A live node that needs a dead node is stranded, unless the need is covered:

- **Alternatives:** it also needs a live node on another branch of the same decision.
- **A conditional need:** it also needs the decision itself, so the branch node applied only if that option was chosen.
- **A replacement:** the dead need was dropped with `replaced_by`, and the node also needs the replacement.

Reconcile a stranded node: replace or remove the need, put it on the same branch with `when`, drop it, or add a decision that settles it.
Every edit prints the nodes it newly strands, `drop --replaced-by` rewires live dependents to the replacement, and before a decision is made `decisions` says what each option would close and strand.

## Links between roadmaps

- A need may name a node in another registered roadmap: `roadmap needs W12 +home-renovation:W40`.
- Done or decided there meets the need; dropped or not taken there strands this node; anything else leaves it `waiting`.
- A link that cannot be resolved (no such roadmap or node, a missing folder, a loop between roadmaps) is a warning, never an error, and the node waits; another roadmap's problems never block an edit here.
- Keep links rare: one per real cross-project dependency, never a copy of another roadmap's structure.
  Renaming a node does not rewrite other roadmaps' links to it; search for them.

## Starting and registering a roadmap

- `roadmap init <project>/roadmap --name <name> --title "..." [--owner "..."] [--purpose "..."] [--timezone Europe/London] [--lane KEY TITLE SUMMARY]` creates the folder (registry, `nodes/`, `.gitignore`, views) and registers it.
  Default prefixes: `W` work, `A` asks, `Q` decisions, `M` milestones, `R` recurring items; one lane, `main`; one party, `owner`.
- `roadmap register <folder> --name <name> [--purpose "..."]` adds an existing roadmap; `--update` changes an entry and `--status archived` takes it out of `portfolio` and `check --all`; `unregister <name>` removes it, leaving the folder untouched.
- The roadmap stays in, and is owned and committed by, its own project; the catalog only knows where it is.
- `roadmap check --all` verifies every active roadmap at once.

## Registry and settings

`registry.json` holds the roadmap's settings and vocabulary:

- `schema` (`roadmap-graph:1`), `title`, `timezone` (an IANA name; the machine's zone when absent), `refs_root` (the folder `project` and `refs` paths are relative to, from the roadmap folder; default `..`).
- `prefixes` (id letters and the kinds each allows), `lanes` (the parallel branches, in display order), `families` (related nodes across lanes), `tags`, `parties` (who can own, be asked or decide).

`define` adds vocabulary and `configure` changes settings, both verified like any edit.

## Layout of a roadmap folder

| Path | What it is |
|---|---|
| `registry.json`, `nodes/`, `notes/` | the roadmap itself, committed with its project |
| `views/INDEX.md`, `views/roadmap.html` | generated by `render` and by every edit; never edited by hand |
| `.logs/roadmap.jsonl` | the activity log, ignored by Git: one JSON line per command, rolled over at 2 MB |
| `.trash/` | node files replaced by `rename` |
